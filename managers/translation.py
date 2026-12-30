#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
翻译管理器
负责处理翻译相关功能，基于 provider 注册表分发到具体翻译API

内置提供者：Edge翻译(免费,国内可直连)、谷歌翻译(免费)、LibreTranslate、必应、百度、有道
扩展方式：在 managers/providers/ 下新建符合约定的模块即可自动注册
"""

import concurrent.futures
import logging
import threading
import time

from .cache_manager import cache_manager
from .error_handler import error_handler
from .provider_common import ProviderChainManager
from .providers import provider_registry
from .providers.base import TARGET_LANGUAGES
from .retry_handler import RetryHandler

logger = logging.getLogger('screenshot-translation')

# 统一重试策略：次数少、间隔短，避免降级链整体耗时过长。
# 主API与降级API都用它：主API若落到基类通用的 3 次/1s 策略，一次瞬时故障会
# 先白等约 3 秒（1s+2s 退避）才降级，还多打一次请求（云端API是算额度/计费的）。
translation_retry_handler = RetryHandler(max_attempts=2, base_delay=0.5)

# 降级链全部失败时返回的标记前缀（不是译文，是给调用方判定的信号）
TRANSLATION_FAILURE_PREFIX = '[翻译失败'


def is_translation_failure(text):
    """
    判定字符串是"译文"还是"翻译失败的标记文本"

    Args:
        text (str): perform_translation 的返回值

    Returns:
        bool: True 表示整条链都没出译文
    """
    return isinstance(text, str) and text.startswith(TRANSLATION_FAILURE_PREFIX)


class TranslationManager(ProviderChainManager):
    """
    翻译管理器类
    负责处理翻译相关功能；分发/重试/失败文本转换由 ProviderChainManager 提供
    """

    # 链式调度基类配置
    _registry = provider_registry
    _default_provider_name = 'edge_free'
    _failure_prefix = TRANSLATION_FAILURE_PREFIX

    # 配置API全挂时依次尝试的免密钥接口（顺序即优先级）。
    # 是否参与由 allow_free_fallback 控制：默认不在用户未同意的情况下把
    # 截图原文自动转交给另一个第三方服务商。
    _FREE_FALLBACKS = ('edge_free', 'google_free')
    # 单次请求的 (连接, 读取) 超时：requests 的超时是按每次 socket 操作算的，
    # 单个数字（原来 30 秒）配上重试与四级降级最坏能等到几分钟
    _CONNECT_TIMEOUT = 5
    _READ_TIMEOUT = 10
    # 一次 perform_translation 的整体时限（含重试、退避与所有降级阶段）：
    # 超过就把剩下的引擎全部跳过，直接给用户失败文本
    _CHAIN_DEADLINE = 25.0

    def _default_retry_handler(self):
        """
        默认重试器：翻译链统一的轻量策略

        主API、配置的降级API与免费兜底接口共用同一套重试参数，
        避免只有主API落回基类的 3 次/1s 通用策略。

        Returns:
            RetryHandler: 翻译重试处理器
        """
        return translation_retry_handler

    def __init__(self, config_manager=None):
        """
        初始化翻译管理器

        Args:
            config_manager: 配置管理器实例
        """
        self.config_manager = config_manager
        self.api_type = 'edge_free'     # 默认使用Edge免费翻译（微软翻译，国内可直连）
        self.fallback_api_type = ''     # 主API失败后的降级API（空为不降级）
        self.target_lang = 'zh'         # 目标语言
        # 没有配置对象时保持编程式调用的原有行为；实际应用总是带配置，
        # 由 [Translation] allow_free_fallback 决定（默认关闭）。
        self.allow_free_fallback = True
        # (连接, 读取) 分开限时：连不上很快放弃，读取给足慢接口的时间
        self.timeout = (self._CONNECT_TIMEOUT, self._READ_TIMEOUT)
        # 单次翻译（含降级与重试）的整体时限；调用方传入 deadline 时以它为准
        self.chain_deadline = self._CHAIN_DEADLINE
        # 复用连接，避免每次请求重建 TCP+TLS；但 requests.Session 不保证
        # 线程安全（并行块翻译与配置页测试会从多个 worker 线程同时用），
        # 所以按线程各留一条，互不干扰
        self._session_local = threading.local()
        self._sessions = set()
        self._session_lock = threading.Lock()
        # 会话代际：reload_config 关闭旧连接池后递增，其他线程 thread-local
        # 里还持有的旧 Session 会在下次使用时自动换新并登记进 _sessions
        self._session_gen = 0
        # 逐块兜底翻译的常驻专用池：固定 worker 数保证 thread-local Session
        # 数量有上限（不再每次新建临时池把短命线程的 Session 永久攒进 _sessions）
        self._block_pool = None
        self._block_pool_lock = threading.Lock()
        self._BLOCK_POOL_WORKERS = 4
        self._closed = False

        # 加载配置
        if config_manager:
            self._load_config()

        logger.info(f"翻译管理器初始化完成，当前API: {self.api_type}，"
                    f"可用提供者: {provider_registry.names()}")

    # 启动预热用的短文本与可预热的接口
    _WARMUP_TEXT = 'Hello'
    # 只有免密钥的免费接口才预热：付费接口（LLM/百度/有道）每次调用都算额度，
    # 不能在用户还没截图时就替用户花钱
    _WARMUP_PROVIDERS = ('edge_free', 'google_free')

    def _free_fallback_names(self):
        """
        本次允许自动兜底的免费接口

        关闭时返回空元组：主接口失败只报失败，不再把原文悄悄发给
        Edge/Google 的免费端点。用户可在设置页「隐私」分组里显式开启。
        """
        return self._FREE_FALLBACKS if self.allow_free_fallback else ()

    def warm_up(self):
        """
        预热翻译链路（供启动后在后台线程调用）

        首个请求要花 0.2~0.3 秒在 DNS 解析与 TLS 握手上，而本应用的使用
        节奏是“按下快捷键就要出结果”：启动后先用一次免费接口的短请求把
        连接池与握手提前付掉，第一次截图就少等这一截。
        任何失败都只记日志，不影响后续使用。

        Returns:
            bool: 预热请求是否成功；未预热（当前接口非免费接口）也返回 False
        """
        try:
            # 预热只发固定的 'Hello'，但仍是在用户没截图时向第三方发起请求：
            # 有配置对象时必须有显式开关（默认关闭）。
            if self.config_manager is not None and \
                    not self.config_manager.is_translation_warmup_enabled():
                logger.debug("启动预热已按隐私设置关闭")
                return False
            if self.api_type not in self._WARMUP_PROVIDERS:
                logger.debug(f"当前接口 {self.api_type} 不做启动预热")
                return False
            if self._resolve_provider(self.api_type) is None:
                return False
            result = self.perform_translation(self._WARMUP_TEXT, force_refresh=True)
            warmed = not self._is_failure(result)
            logger.info(f"翻译链路预热{'成功' if warmed else '失败'}: {str(result)[:40]}")
            return warmed
        except Exception as e:
            logger.warning(f"翻译链路预热异常: {e}")
            return False

    def _load_config(self):
        """加载配置"""
        try:
            self.api_type = self.config_manager.get_api_type()
            self.fallback_api_type = self.config_manager.get_fallback_api_type()
            self.target_lang = self.config_manager.get_target_lang()
            free_fallback_getter = getattr(
                self.config_manager, 'is_free_fallback_allowed', None)
            self.allow_free_fallback = (bool(free_fallback_getter())
                                        if free_fallback_getter else True)
            logger.info(f"从配置加载: api_type={self.api_type}, "
                        f"fallback={self.fallback_api_type}, target={self.target_lang}, "
                        f"free_fallback={self.allow_free_fallback}")
        except Exception as e:
            logger.error(f"加载配置失败: {e}")

    def reload_config(self):
        """重新加载配置（配置窗口保存后调用），同时释放旧的空闲连接池"""
        self._close_all_sessions()
        self._load_config()

    def set_api_type(self, api_type):
        """
        设置翻译API类型

        Args:
            api_type (str): API类型
        """
        self.api_type = api_type
        logger.info(f"翻译API类型已设置为: {api_type}")

    def set_target_lang(self, target_lang):
        """
        设置目标语言

        Args:
            target_lang (str): 目标语言代码
        """
        self.target_lang = target_lang
        logger.info(f"目标语言已设置为: {target_lang}")

    def get_target_languages(self):
        """获取支持的目标语言列表，供UI使用"""
        return TARGET_LANGUAGES

    def perform_translation(self, text, force_refresh=False, target_lang=None,
                            cancel_event=None, deadline=None, stats=None):
        """
        执行翻译（带缓存支持）

        Args:
            text (str): 要翻译的文本
            force_refresh (bool): 为True时跳过缓存重新翻译（结果仍会写回缓存）
            target_lang (str): 本次翻译的目标语言；None时使用全局配置
            cancel_event (threading.Event 或 None): 用户已经不等了（关遮罩、
                重画选区）时置位，链路立刻收手，不再重试也不再往下降级
            deadline (float 或 None): 整体截止时间戳；逐块并发翻译时由调用方
                传入同一个时限，None时按本类的链时限自算
            stats (dict 或 None): 调用方自带的统计字典，调用后会被就地补上
                cache_hit / served_by / used_fallback / failed / calls，
                供埋点使用（并发调用时每个调用方各传各的，互不干扰）

        Returns:
            str: 翻译后的文本
        """
        effective_target = target_lang or self.target_lang

        if not text or not text.strip():
            return ""

        if deadline is None:
            deadline = time.monotonic() + self.chain_deadline

        if stats is not None:
            stats['calls'] = stats.get('calls', 0) + 1

        logger.info(f"开始翻译，API类型: {self.api_type}，目标语言: {effective_target}，"
                    f"强制刷新: {force_refresh}")

        # 检查缓存（强制刷新时跳过）
        if not force_refresh:
            cached_result = self._get_cached(text, effective_target)
            if cached_result is not None:
                if stats is not None:
                    stats['cache_hit'] = True
                    stats['served_by'] = 'cache'
                    stats['failed'] = False
                logger.info("使用缓存的翻译结果")
                return cached_result

        if stats is not None:
            stats['cache_hit'] = False

        try:
            result, serving_api = self._dispatch_with_serving(
                text, effective_target, deadline=deadline,
                cancel_event=cancel_event)

            if stats is not None:
                stats['served_by'] = serving_api
                stats['used_fallback'] = bool(
                    serving_api and serving_api != self.api_type)
                stats['failed'] = self._is_failure(result)

            # 缓存按“真正出译文的引擎”记账：记在配置引擎名下，兜底引擎的
            # 译文就会顶着主引擎的名字被长期复用，换了密钥也看不出来
            if result and not self._is_failure(result):
                self._cache_result(
                    text, serving_api or self.api_type, effective_target, result)

            return result

        except Exception as e:
            # 这段跑在线程池里：print_exc 只会打到 stderr（打包后连控制台
            # 都没有），必须进日志才查得到
            logger.exception(f"翻译失败: {e}")
            if stats is not None:
                stats['failed'] = True
                stats['served_by'] = None
            return error_handler.handle_translation_error(e)

    @property
    def session(self):
        """当前线程复用的连接会话（每个线程一条，Session 非线程安全）"""
        return self._session_for_thread()

    def _session_for_thread(self):
        """
        取当前线程的连接会话，没有就建一条并登记（退出时统一关闭）

        Returns:
            requests.Session: 当前线程专用会话
        """
        session = getattr(self._session_local, 'session', None)
        if session is not None and \
                getattr(session, '_tm_gen', None) != self._session_gen:
            session = None
        if session is None:
            # 延迟导入：启动期不需要 urllib3，首个翻译请求（或预热）时再付
            import requests
            session = requests.Session()
            session._tm_gen = self._session_gen
            self._session_local.session = session
            with self._session_lock:
                if not self._closed:
                    self._sessions.add(session)
        return session

    def _close_all_sessions(self):
        """关闭并清空当前登记的连接池，其他线程持有的旧会话按代际自动淘汰"""
        with self._session_lock:
            self._session_gen += 1
            sessions = list(self._sessions)
            self._sessions.clear()
        for session in sessions:
            try:
                session.close()
            except Exception as e:
                logger.debug(f"关闭翻译连接池失败: {e}")

    def map_in_block_pool(self, fn, items, workers=4):
        """
        在常驻逐块翻译池里并发执行 fn（供逐块兜底复用 worker 与连接）

        Args:
            fn: 单元素处理函数
            items: 输入可迭代对象
            workers: 本次任务希望的并发度（上限 _BLOCK_POOL_WORKERS）

        Returns:
            list: 与 items 顺序一致的结果列表
        """
        items = list(items)
        if not items or self._closed:
            return [fn(item) for item in items]
        if workers <= 1 or len(items) <= 1:
            return [fn(item) for item in items]
        with self._block_pool_lock:
            if self._block_pool is None:
                self._block_pool = concurrent.futures.ThreadPoolExecutor(
                    max_workers=self._BLOCK_POOL_WORKERS,
                    thread_name_prefix='tm-block')
            pool = self._block_pool
        try:
            return list(pool.map(fn, items))
        except RuntimeError:
            # 与 close() 并发触发了池关闭：退化为当前线程串行，不让用户丢结果
            return [fn(item) for item in items]

    def close(self):
        """释放常驻逐块池与所有线程的连接池（退出清理时调用，可重复调用）"""
        if self._closed:
            return
        self._closed = True
        with self._block_pool_lock:
            pool, self._block_pool = self._block_pool, None
        if pool is not None:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        self._close_all_sessions()

    # ---- 缓存 ----

    def _cache_names(self):
        """
        本次降级链可能出译文的引擎名（按优先级去重）

        写入按实际服务的引擎命名，读取就得沿同一条链查一遍：否则主引擎
        坏掉期间同一句话每次都 miss、每次都重跑整条链，纯属浪费。

        Returns:
            list[str]: 引擎名列表，顺序与降级链一致
        """
        names = []
        for name in (self.api_type, self.fallback_api_type,
                     *self._free_fallback_names()):
            if not name or name in names:
                continue
            if provider_registry.get(name) is None:
                continue
            names.append(name)
        return names or [self.api_type]

    @staticmethod
    def _cache_key(api_name, target_lang):
        """缓存键里的API标识：引擎名 + 目标语言，避免不同语言结果混淆"""
        return f"{api_name}:{target_lang}"

    def _get_cached(self, text, target_lang=None):
        """沿降级链的引擎名依次查缓存，返回第一个命中的译文"""
        lang = target_lang or self.target_lang
        try:
            for name in self._cache_names():
                cached = cache_manager.get_cached_translation(
                    text, self._cache_key(name, lang))
                if cached:
                    # 空串不算命中：没有一种输入的正常译文是空的，而老版本
                    # 确实把接口偶发的空结果缓存过，命中它只会次次显示空白
                    return cached
        except Exception as e:
            logger.warning(f"读取缓存失败: {e}")
        return None

    def _cache_result(self, text, api_name, target_lang, result):
        """把译文写回缓存；写失败只记日志，不影响本次结果"""
        try:
            cache_manager.cache_translation(
                text, self._cache_key(api_name, target_lang), result)
        except Exception as e:
            logger.warning(f"写入缓存失败: {e}")

    # ---- 降级链 ----

    @staticmethod
    def _chain_open(deadline, cancel_event):
        """降级链是否还值得继续（时限未到，用户也没取消）"""
        if cancel_event is not None and cancel_event.is_set():
            return False
        return deadline is None or time.monotonic() < deadline

    def _dispatch_translation(self, text, target_lang=None, deadline=None,
                              cancel_event=None):
        """
        按当前API类型分发翻译，只关心译文文本

        Args:
            text (str): 要翻译的文本
            target_lang (str): 目标语言；None时使用全局配置
            deadline (float 或 None): 整体截止时间戳；None时自行按链时限计算
            cancel_event (threading.Event 或 None): 取消信号

        Returns:
            str: 翻译后的文本，全部失败时返回 [翻译失败] 前缀文本
        """
        return self._dispatch_with_serving(
            text, target_lang, deadline, cancel_event)[0]

    def _dispatch_with_serving(self, text, target_lang=None, deadline=None,
                               cancel_event=None):
        """
        分发翻译，失败时按降级链依次尝试：
        主API(带重试) -> 配置的降级API(轻量重试) -> Edge/谷歌免费翻译(兜底)

        整条链共用一个时限：四级降级 × 每级两次尝试 × 读超时，最坏能等到
        几分钟，而用户的耐心是以秒计的；到点就直接返回失败文本。

        Args:
            text (str): 要翻译的文本
            target_lang (str): 目标语言；None时使用全局配置
            deadline (float 或 None): 整体截止时间戳；None时按链时限自算
            cancel_event (threading.Event 或 None): 取消信号

        Returns:
            tuple(str, str 或 None): (译文或失败文本, 实际出译文的引擎名)
        """
        effective_target = target_lang or self.target_lang
        if deadline is None:
            deadline = time.monotonic() + self.chain_deadline

        provider_cls = self._resolve_provider(self.api_type)
        if provider_cls is None:
            return f"{self._failure_prefix}] {text}", None

        result, served = self._translate_via(
            provider_cls, text, target_lang=effective_target,
            deadline=deadline, cancel_event=cancel_event)
        if served is not None:
            return result, served

        # 1) 主API彻底失败时，先尝试配置的降级API
        if self.fallback_api_type and self._chain_open(deadline, cancel_event):
            fallback_cls = provider_registry.get(self.fallback_api_type)
            if fallback_cls is not None and fallback_cls is not provider_cls:
                logger.warning(f"主API失败，尝试降级API: {self.fallback_api_type}")
                result, served = self._translate_via(
                    fallback_cls, text, target_lang=effective_target,
                    retry_handler=translation_retry_handler,
                    deadline=deadline, cancel_event=cancel_event)
                if served is not None:
                    return result, served

        # 2) 用户显式同意后才兜底免密钥的免费接口（Edge国内可直连，Google质量更好）
        #    已经试过的引擎不再重复走：配置的降级API本身就可以填 edge_free，
        #    只跟主API去重的话同一个引擎要在链上被跑两遍，时限白烧一半
        tried = {provider_cls.name}
        if self.fallback_api_type:
            tried.add(self.fallback_api_type)
        free_fallbacks = self._free_fallback_names()
        if not free_fallbacks:
            logger.info("免费第三方兜底已按隐私设置关闭，不再转发原文")
        for free_name in free_fallbacks:
            if not self._chain_open(deadline, cancel_event):
                logger.warning("翻译链时限已用尽或被取消，跳过剩余兜底接口")
                break
            free_cls = provider_registry.get(free_name)
            if free_cls is None or free_name in tried:
                continue
            logger.warning(f"所有配置API均失败，兜底尝试免费接口: {free_name}")
            result, served = self._translate_via(
                free_cls, text, target_lang=effective_target,
                retry_handler=translation_retry_handler,
                deadline=deadline, cancel_event=cancel_event)
            if served is not None:
                return result, served

        if not (result or '').strip():
            # 走到这里每个引擎要么明确失败、要么只给出空串。空译文对用户来说
            # 和失败没有区别，必须落成可重试的失败标记而不是让遮罩显示一片空
            return f"{self._failure_prefix}] {text}", None
        return result, None

    def _translate_via(self, provider_cls, text, target_lang=None,
                       retry_handler=None, deadline=None, cancel_event=None):
        """
        通过指定provider翻译，自带重试；失败返回错误文本而非抛异常，
        保证降级链能继续往下走（由公共基类的 _run_provider 实现）

        Args:
            provider_cls: provider类
            text (str): 要翻译的文本
            target_lang (str): 目标语言；None时使用全局配置
            retry_handler: 重试处理器，缺省用主重试器（见 _default_retry_handler）
            deadline (float 或 None): 整条链的截止时间戳，用于夹单次请求超时
                与分块循环
            cancel_event (threading.Event 或 None): 取消信号

        Returns:
            tuple(str, str 或 None): (译文或失败文本, 成功时的引擎名)
        """
        effective_target = target_lang or self.target_lang

        def factory():
            provider = provider_cls(
                config_manager=self.config_manager,
                session=self.session,
                timeout=self.timeout,
            )
            # 长文本会分块逐次请求，块循环靠这个时限提前收手
            provider.deadline = deadline
            return provider

        def call(provider, deadline=None):
            return provider.translate(text, source='auto', target=effective_target)

        def failure_text(err):
            return f"{self._failure_prefix}] {text}"

        result = self._run_provider(factory, call, failure_text, retry_handler,
                                    deadline=deadline, cancel_event=cancel_event)
        if self._is_failure(result):
            return result, None
        if not (result or '').strip():
            # 空串不是译文：接口偶发返回空结果时把它记成"这个引擎成功了"，
            # 降级链就此止步，用户只看到一块空白而不是可重试的失败提示
            logger.warning(f"provider {provider_cls.name} 返回空译文，继续降级")
            return result, None
        return result, provider_cls.name

    def test_translation(self, text="Hello, world!"):
        """
        测试当前翻译API是否可用（配置窗口使用）

        Args:
            text (str): 测试文本

        Returns:
            tuple[bool, str]: (是否成功, 结果或错误信息)
        """
        try:
            result = self._dispatch_translation(text)
            if self._is_failure(result):
                return False, result
            return True, result
        except Exception as e:
            return False, str(e)

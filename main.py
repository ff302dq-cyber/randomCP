import re
import random
import time
from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star, register
from astrbot.api import AstrBotConfig
import astrbot.api.message_components as Comp
from astrbot import logger


DEFAULT_AI_PROMPT = """你是一个专业的八卦小报标题写手，擅长编造荒诞离谱的造谣新闻。
请生成一条包含人物占位符的八卦造谣标题。

格式要求（必须严格遵守，否则你会被开除）：
- 必须包含 {A} 和 {B} 两个占位符代表人名
- 可以加入 {C} 作为第三个人（可选，不强求）
- 占位符格式严格为大写字母加花括号：{A} {B} {C}，不允许出现 {D} {E} 等其他占位符
- 只输出一条标题文本，不要加引号包裹，不要加序号，不要解释，不要说"好的"

风格要求：
- 像街头八卦小报、微博热搜爆料、群友深夜发疯造谣
- 越荒诞越好，越离谱越好，要让人笑出来
- 可以用的元素：偷拍、截图曝光、手滑误发、聊天记录泄露、外卖订单暴露、快递被拆、朋友圈社死、被抓包、监控拍到、知情人士爆料等

示例（学这个味道，不要照抄）：
劲爆！{A}在工作群手滑分享了名为“{B}专属调教指南.pdf”的文件，虽然10秒内撤回，但已有三百人下载传阅！
独家！{A}的情趣用品订单被曝光，收货地址赫然是{B}家！
震惊！{A}和{B}的合照被{C}PS成了婚纱照发到朋友圈，点赞数已突破四位数！
有人在凌晨三点看到{A}从{B}家出来的，手里揣着{B}的胸罩！"""


@register("astrbot_plugin_randomcp", "菌菌", "随机CP配对插件", "1.2.0", "https://github.com/ff302dq-cyber/randomCP")
class RandomCPPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.recent_pairs: list[tuple] = []
        self.recent_templates: list[str] = []
        self._last_rcp: dict[str, float] = {}  # 每个群上一次抽 CP 的时间，冷却用

    def _parse_pool(self) -> list[dict]:
        """解析CP池，每项格式为 'QQ号,名字'"""
        raw_pool: list[str] = self.config.get("cp_pool", [])
        pool = []
        for item in raw_pool:
            item = item.strip()
            if "," in item:
                parts = item.split(",", 1)
                pool.append({"qq": parts[0].strip(), "name": parts[1].strip(), "source": "tiangan"})
            elif "\uff0c" in item:
                parts = item.split("\uff0c", 1)
                pool.append({"qq": parts[0].strip(), "name": parts[1].strip(), "source": "tiangan"})
        return pool

    def _parse_member_pool(self) -> list[dict]:
        """解析群友池，每项是QQ号字符串。"""
        raw_pool: list[str] = self.config.get("member_pool", [])
        pool = []
        seen = set()
        for item in raw_pool:
            qq = str(item or "").strip()
            if not re.match(r"^\d{5,11}$", qq):
                continue
            if qq in seen:
                continue
            seen.add(qq)
            pool.append({"qq": qq, "source": "member"})
        return pool

    def _build_pool(self, pool_mode: str) -> list[dict]:
        tiangan_pool = self._parse_pool()
        member_pool = self._parse_member_pool()

        if pool_mode == "tiangan":
            return tiangan_pool
        if pool_mode == "member":
            return member_pool
        if pool_mode == "mix":
            merged = []
            seen = set()
            for person in tiangan_pool + member_pool:
                qq = person.get("qq", "")
                if not qq or qq in seen:
                    continue
                seen.add(qq)
                merged.append(person)
            return merged
        return tiangan_pool

    def _get_group_id(self, event: AstrMessageEvent) -> str:
        try:
            group_id = event.get_group_id()
            if group_id:
                return str(group_id)
        except Exception:
            pass
        return str(getattr(event.message_obj, "group_id", "") or "").strip()

    def _validate_ai_template(self, text: str) -> bool:
        """校验AI生成的模板格式是否合法"""
        text = text.strip()
        if not text:
            return False
        # 必须包含 {A} 和 {B}
        if "{A}" not in text or "{B}" not in text:
            return False
        # 不允许出现 {D} {E} 等非法占位符
        illegal = re.findall(r"\{[D-Z]\}", text)
        if illegal:
            return False
        # 不能太长（防止AI输出一大段）
        if len(text) > 200:
            return False
        return True

    async def _generate_ai_template(self, event: AstrMessageEvent) -> str | None:
        """调用AI生成一条模板，失败返回 None"""
        try:
            ai_prompt = self.config.get("ai_prompt", "").strip()
            if not ai_prompt:
                ai_prompt = DEFAULT_AI_PROMPT

            provider_id = await self.context.get_current_chat_provider_id(
                umo=event.unified_msg_origin
            )
            if not provider_id:
                logger.warning("[RandomCP] 未找到可用的LLM provider，降级使用预设模板")
                return None

            llm_resp = await self.context.llm_generate(
                chat_provider_id=provider_id,
                prompt=ai_prompt,
            )

            result = llm_resp.completion_text.strip()
            # 清理AI可能加的引号包裹
            if (result.startswith('"') and result.endswith('"')) or \
               (result.startswith("'") and result.endswith("'")):
                result = result[1:-1].strip()
            # 清理可能的序号前缀
            result = re.sub(r"^\d+[\.\、]\s*", "", result)

            if self._validate_ai_template(result):
                logger.info(f"[RandomCP] AI生成模板成功：{result}")
                return result
            else:
                logger.warning(f"[RandomCP] AI生成的模板格式不合法，降级使用预设模板。原文：{result}")
                return None

        except Exception as e:
            logger.warning(f"[RandomCP] AI生成模板出错，降级使用预设模板：{e}")
            return None

    def _pick_people(self, pool: list[dict], num_needed: int, max_recent: int) -> list[dict] | None:
        """从池子里抽人，带防重复"""
        if len(pool) < num_needed:
            return None

        selected = random.sample(pool, num_needed)
        pair_key = tuple(sorted(p["qq"] for p in selected))

        if max_recent > 0:
            attempts = 0
            max_attempts = min(20, len(pool) * (len(pool) - 1))
            while pair_key in self.recent_pairs and attempts < max_attempts:
                selected = random.sample(pool, num_needed)
                pair_key = tuple(sorted(p["qq"] for p in selected))
                attempts += 1

            self.recent_pairs.append(pair_key)
            if len(self.recent_pairs) > max_recent:
                self.recent_pairs.pop(0)

        return selected

    def _remember_pair(self, selected: list[dict], max_recent: int):
        if max_recent <= 0:
            return
        pair_key = tuple(sorted(p["qq"] for p in selected))
        self.recent_pairs.append(pair_key)
        if len(self.recent_pairs) > max_recent:
            self.recent_pairs.pop(0)

    def _pick_mix_people(
        self,
        tiangan_pool: list[dict],
        member_pool: list[dict],
        num_needed: int,
        max_recent: int,
    ) -> list[dict] | None:
        """混搭抽人，保证天干和群友都有人被抽中。"""
        if not tiangan_pool or not member_pool:
            return None

        attempts = 0
        max_attempts = 30
        while attempts < max_attempts:
            selected = None
            if num_needed == 2:
                selected = random.sample(tiangan_pool, 1) + random.sample(member_pool, 1)
            elif num_needed == 3:
                if len(tiangan_pool) >= 2 and len(member_pool) >= 2:
                    if random.random() < 0.5:
                        selected = random.sample(tiangan_pool, 1) + random.sample(member_pool, 2)
                    else:
                        selected = random.sample(tiangan_pool, 2) + random.sample(member_pool, 1)
                elif len(tiangan_pool) >= 2:
                    selected = random.sample(tiangan_pool, 2) + random.sample(member_pool, 1)
                elif len(member_pool) >= 2:
                    selected = random.sample(tiangan_pool, 1) + random.sample(member_pool, 2)

            if not selected:
                return None

            random.shuffle(selected)
            pair_key = tuple(sorted(p["qq"] for p in selected))
            if max_recent <= 0 or pair_key not in self.recent_pairs:
                self._remember_pair(selected, max_recent)
                return selected
            attempts += 1

        self._remember_pair(selected, max_recent)
        return selected

    def _pick_template(self, templates: list[str], pool_size: int, max_recent_templates: int) -> str | None:
        """随机选一条模板，自动过滤人数不够的三人模板，带防重复"""
        if pool_size >= 3:
            available = templates
        else:
            available = [t for t in templates if "{C}" not in t]

        if not available:
            return None

        # 模板防重复：优先从没用过的里面选
        if max_recent_templates > 0:
            fresh = [t for t in available if t not in self.recent_templates]
            # 如果全用过了就不过滤了，从全部里面选
            if fresh:
                available = fresh

        chosen = random.choice(available)

        if max_recent_templates > 0:
            self.recent_templates.append(chosen)
            if len(self.recent_templates) > max_recent_templates:
                self.recent_templates.pop(0)

        return chosen

    def _template_num_needed(self, template: str) -> int:
        return 3 if "{C}" in template else 2

    def _template_available(
        self,
        template: str,
        pool_mode: str,
        tiangan_pool: list[dict],
        member_pool: list[dict],
    ) -> bool:
        num_needed = self._template_num_needed(template)
        if pool_mode == "tiangan":
            return len(tiangan_pool) >= num_needed
        if pool_mode == "member":
            return len(member_pool) >= num_needed
        if pool_mode == "mix":
            if not tiangan_pool or not member_pool:
                return False
            if num_needed == 2:
                return True
            return len(tiangan_pool) + len(member_pool) >= 3 and (
                len(tiangan_pool) >= 2 or len(member_pool) >= 2
            )
        return False

    def _pick_available_template(self, templates: list[str], max_recent_templates: int) -> str | None:
        if not templates:
            return None

        available = templates
        if max_recent_templates > 0:
            fresh = [t for t in available if t not in self.recent_templates]
            if fresh:
                available = fresh

        chosen = random.choice(available)
        if max_recent_templates > 0:
            self.recent_templates.append(chosen)
            if len(self.recent_templates) > max_recent_templates:
                self.recent_templates.pop(0)
        return chosen

    async def _get_member_name(self, event: AstrMessageEvent, qq: str, group_id: str) -> str:
        """获取群成员群名片，失败时返回QQ号。"""
        try:
            from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
                AiocqhttpMessageEvent,
            )

            if isinstance(event, AiocqhttpMessageEvent):
                result = await event.bot.api.call_action(
                    "get_group_member_info",
                    group_id=int(group_id),
                    user_id=int(qq),
                    no_cache=False,
                )
                data = result.get("data", result) if isinstance(result, dict) else {}
                card = str(data.get("card", "") or "").strip()
                nickname = str(data.get("nickname", "") or "").strip()
                return card or nickname or qq
        except Exception as e:
            logger.warning(f"[RandomCP] 获取群成员名片失败 qq={qq}: {e}")
        return qq

    async def _build_chain_name(
        self,
        event: AstrMessageEvent,
        template: str,
        selected: list[dict],
        group_id: str,
    ) -> str:
        """静默版：用文字名字替换，不真实@。"""
        keys = ["A", "B", "C"]
        mapping = {}
        for i, person in enumerate(selected):
            if i >= len(keys):
                break
            if person.get("name"):
                mapping[keys[i]] = person["name"]
            else:
                mapping[keys[i]] = await self._get_member_name(event, person["qq"], group_id)

        result = template
        for key, name in mapping.items():
            result = result.replace("{" + key + "}", name)
        return result

    def _cooldown_left(self, event: AstrMessageEvent) -> float:
        """rcp/rcpm/rcpg 共用一个冷却，按群算（私聊按人算）。返回还剩几秒，0 表示可以抽"""
        try:
            cd = float(self.config.get("cooldown_seconds", 10) or 0)
        except (TypeError, ValueError):
            cd = 10.0
        if cd <= 0:
            return 0.0
        key = str(event.get_group_id() or f"p{event.get_sender_id()}")
        left = cd - (time.time() - self._last_rcp.get(key, 0.0))
        if left > 0:
            return left
        self._last_rcp[key] = time.time()
        return 0.0

    async def _do_rcp(self, event: AstrMessageEvent, pool_mode: str = "tiangan"):
        """核心逻辑：随机CP配对（静默版：用名字替换，不真实@人）"""
        left = self._cooldown_left(event)
        if left > 0:
            # 冷却期间的指令直接丢掉，不排队、不留到冷却结束后
            event.stop_event()
            if not self.config.get("cooldown_silent", True):
                yield event.chain_result(self._reply_chain(event, f"月老还在打结，{int(left) + 1} 秒后再抽。"))
            return
        tiangan_pool = self._parse_pool()
        member_pool = self._parse_member_pool()
        pool = self._build_pool(pool_mode)
        templates: list[str] = self.config.get("templates", [])
        max_recent: int = self.config.get("max_recent", 5)
        max_recent_templates: int = self.config.get("max_recent_templates", 10)
        ai_probability: int = self.config.get("ai_probability", 0)

        if pool_mode == "mix" and not tiangan_pool:
            yield event.plain_result("天干池是空的，混搭模式需要至少有天干和群友各1人")
            return
        if pool_mode == "mix" and not member_pool:
            yield event.plain_result("群友池是空的，快用 rcpjoin 报名吧")
            return
        if len(pool) < 2:
            if pool_mode == "member":
                yield event.plain_result("群友CP池里至少要有2个人才能玩啊！可以用 rcpjoin QQ号 报名。")
            elif pool_mode == "mix":
                yield event.plain_result("天干池和群友池加起来至少要有2个人才能玩啊！")
            else:
                yield event.plain_result("CP池里至少要有2个人才能玩啊！快去后台加人！")
            return
        if not templates and ai_probability <= 0:
            yield event.plain_result("模板库是空的，AI生成也没开，快去后台配置一下！")
            return

        available_templates = [
            t for t in templates
            if self._template_available(t, pool_mode, tiangan_pool, member_pool)
        ]

        template = None
        num_needed = 2

        # 掷骰子决定是否走AI生成
        use_ai = ai_probability > 0 and random.randint(1, 100) <= ai_probability
        if use_ai:
            ai_template = await self._generate_ai_template(event)
            if ai_template and self._template_available(ai_template, pool_mode, tiangan_pool, member_pool):
                template = ai_template
                num_needed = 3 if "{C}" in template else 2

        # AI没生成出来（或没开AI），走预设模板
        if template is None:
            if not available_templates:
                yield event.plain_result("当前模式没有可用模板，检查一下模板人数和池子人数吧！")
                return
            template = self._pick_available_template(available_templates, max_recent_templates)
            if template is None:
                yield event.plain_result("当前没有可用模板，检查一下配置吧！")
                return
            num_needed = self._template_num_needed(template)

        # 抽人
        if pool_mode == "mix":
            selected = self._pick_mix_people(tiangan_pool, member_pool, num_needed, max_recent)
        else:
            selected = self._pick_people(pool, num_needed, max_recent)
        if selected is None:
            yield event.plain_result("CP池人数不够，快去后台加人！")
            return

        # 输出：一律静默，只写名字不真实@
        text = await self._build_chain_name(event, template, selected, self._get_group_id(event))
        yield event.plain_result(text)

    def _parse_qq_arg(self, event: AstrMessageEvent, command_name: str) -> str:
        text = str(getattr(event, "message_str", "") or "").strip()
        text = re.sub(rf"^{re.escape(command_name)}\s*", "", text, flags=re.I).strip()
        match = re.search(r"(\d{5,11})\s*$", text)
        return match.group(1) if match else text

    def _get_member_pool_config(self) -> list[str]:
        raw_pool = self.config.get("member_pool", []) or []
        member_pool = []
        seen = set()
        for item in raw_pool:
            qq = str(item or "").strip()
            if not re.match(r"^\d{5,11}$", qq):
                continue
            if qq in seen:
                continue
            seen.add(qq)
            member_pool.append(qq)
        return member_pool

    def _save_member_pool(self, member_pool: list[str]):
        self.config["member_pool"] = member_pool
        if hasattr(self.config, "save_config"):
            self.config.save_config()
        else:
            logger.warning("[RandomCP] 当前配置对象不支持 save_config()，member_pool 可能无法持久化")

    def _reply_chain(self, event: AstrMessageEvent, text: str) -> list:
        chain = []
        message_id = getattr(event.message_obj, "message_id", None)
        if message_id is not None:
            chain.append(Comp.Reply(id=message_id))
        chain.append(Comp.Plain(text=text))
        return chain

    @filter.command("rcp")
    async def random_cp(self, event: AstrMessageEvent):
        """随机CP配对（天干池，静默版）"""
        async for result in self._do_rcp(event, pool_mode="tiangan"):
            yield result

    @filter.command("rcpm")
    async def random_cp_mix(self, event: AstrMessageEvent):
        """随机CP配对（天干+群友混搭，静默版）"""
        async for result in self._do_rcp(event, pool_mode="mix"):
            yield result

    @filter.command("rcpg")
    async def random_cp_group(self, event: AstrMessageEvent):
        """随机CP配对（群友池，静默版）"""
        async for result in self._do_rcp(event, pool_mode="member"):
            yield result

    @filter.command("rcpjoin")
    async def rcp_join(self, event: AstrMessageEvent):
        """群友自愿加入群友CP池。"""
        qq = self._parse_qq_arg(event, "rcpjoin")
        if not re.match(r"^\d{5,11}$", qq):
            yield event.plain_result("请输入正确的QQ号，格式：rcpjoin QQ号")
            return

        member_pool = self._get_member_pool_config()
        if qq in member_pool:
            yield event.chain_result(
                self._reply_chain(event, "这个QQ号已经在随机CP池里了，不用重复报名啦！")
            )
            return

        member_pool.append(qq)
        self._save_member_pool(member_pool)
        yield event.plain_result(f"报名成功！QQ {qq} 已加入随机CP池，准备好被命运之线缠上了吗~")

    @filter.command("rcpquit")
    async def rcp_quit(self, event: AstrMessageEvent):
        """群友自愿退出群友CP池。"""
        qq = self._parse_qq_arg(event, "rcpquit")
        if not re.match(r"^\d{5,11}$", qq):
            yield event.plain_result("请输入正确的QQ号，格式：rcpquit QQ号")
            return

        member_pool = self._get_member_pool_config()
        if qq not in member_pool:
            yield event.chain_result(
                self._reply_chain(event, "这个QQ号不在随机CP池里……")
            )
            return

        member_pool = [item for item in member_pool if item != qq]
        self._save_member_pool(member_pool)
        yield event.plain_result("已退出随机CP池。")

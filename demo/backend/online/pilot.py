"""Auto demo pilot (开发说明 §9.7): the simulated operator executes the
navigation's suggestions (with configurable delay / scaling) inside loop
blocks; ordinary steps and field work use the operator bot's own behaviour.
It acts only through the simulator, exactly like a person at the DCS panel."""
from __future__ import annotations

from typing import Callable

from ..operator_bot.bot import OperatorBot, Style
from ..sim.model import FurnaceSim


class Pilot(OperatorBot):
    def __init__(self, sim: FurnaceSim, nav, cfg: dict, seed: int = 0, profile=None):
        super().__init__(sim, Style(strategy="feed_first"), seed=seed, standby_s=cfg["standby_s"], post_s=0,
                         time_scale=profile.time_scale if profile else 1.0,
                         window=profile.window if profile else None)
        self.nav = nav
        self.cfg = cfg
        self.done_sugs: set[int] = set()
        self.own_rounds: set[str] = set()
        self.plan_irrelevant = lambda horizon_s: None                                   # 自动演示不造无关日志

    # 准备步：等导航“进入主流程”后再通料
    def _ph_PREP(self) -> None:
        if self.sub == "enter":
            super()._ph_PREP()
            return
        if not self.queue and self.nav.stage not in (None, "PREP"):
            self.close_step(self.t)
            self.phase, self.sub = "13", "enter"

    def _ph_18(self) -> None:
        super()._ph_18()
        if self.phase != "18" and self.cfg.get("confirm_field", True):
            self.nav.confirm_field(auto=True)

    def _loop(self, code: str, exit_fn: Callable[[], bool], plan_round: Callable[[], None]) -> None:
        if self.sub == "enter":
            self.sub = "wait"
            return
        seq = self.SEQUENCE
        nav_i = seq.index(self.nav.stage) if self.nav.stage in seq else len(seq)
        if self.sub == "wait" and nav_i > seq.index(code):              # 导航已退出本循环块
            self.phase, self.sub = seq[seq.index(code) + 1], "enter"
            return
        if self.sub == "wait" and nav_i < seq.index(code) and code not in self.own_rounds:
            self.own_rounds.add(code)          # 导航还停在上一步（如步 18 未确认）：先按自己的习惯做一轮
            plan_round()
            self.sub = "acting"
            return
        if self.sub == "acting":
            if not self.queue:
                self.sub = "wait"
            return
        sug = self.nav.current_suggestion
        if not sug or sug.get("kind") != "loop" or sug["step"] != code or sug["id"] in self.done_sugs:
            return
        if sug["status"] not in ("shown", "acked") or self.t < sug["t"] + self.cfg["delay_s"]:
            return
        use = sug["alternative"] if sug.get("alternative") and sug.get("violations") else sug
        k = float(self.cfg.get("scale", 1.0))
        for a in use["actions"]:
            def act(a=a):
                if a["symbol"] in ("FEED_UP", "FUEL_UP", "COT_UP"):
                    self.leading()
                val = a["from"] + (a["to"] - a["from"]) * k
                for tag in a["tags"]:
                    base = self.sim.cmd.get(tag, a["from"])
                    self.write(tag, round(base + (val - a["from"]), 3), f"按建议 #{sug['id']}")
            self.schedule_abs(a["t_s"], act)          # 建议的动作时刻已按参数组换算
        if any(a["symbol"] == "FEED_UP" for a in use["actions"]):       # 风门不在单轮建议里：操作员按自己的判断调
            self._damper(max(a["t_s"] for a in use["actions"]) / self.ts + 15)
        self.done_sugs.add(sug["id"])
        self.sub = "acting"

    # 投后阶段（概要设计 v0.3 §3.4）：模拟操作员把 QIC 投自动，再逐项勾选投后核对
    def post_tick(self) -> None:
        nav, sim = self.nav, self.sim
        el = sim.t - getattr(nav, "_post_t0", sim.t)
        if el >= self.cfg.get("post_auto_after_s", 60):
            for h in sim.cfg["hearths"]:
                tag = sim.tm.hearth[h]["qic_mode"]
                if sim.cmd.get(tag) == 0:
                    self.write(tag, 1, "投后：QIC 投自动")
        if el >= self.cfg.get("post_check_after_s", 120) and nav.post:
            for m in nav.post["manual"]:
                if m["ready"] and not m["ok"]:
                    nav.check_post(m["id"], True)

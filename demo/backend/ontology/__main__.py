"""python -m backend.ontology [publish|versions|check] — 轻量本体命令行。"""
import argparse
import json
from collections import Counter

from ..store import db as store
from .loader import load_definitions
from .versions import diff, list_versions, publish


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "publish", "versions"])
    ap.add_argument("--note", default="")
    ap.add_argument("--db", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "check":
        o = load_definitions()
        print("本体定义校验通过：", dict(Counter(x.type for x in o.objects.values())), f"关系 {len(o.relations())}")
        return
    con = store.connect(a.db)
    if a.cmd == "publish":
        ver, created = publish(con, note=a.note)
        print(f"{ver} {'已发布' if created else '无变化，未生成新版本'}")
    for v in list_versions(con):
        print(v["version"], v["created_ts"], v["status"], v["note"], json.dumps(
            {k: (len(x) if isinstance(x, list) else x) for k, x in v["diff"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()

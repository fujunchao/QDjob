"""在独立目录编辑版本和普通档案，不加载原版编辑器。"""

import argparse
import json
import sys

from core.profiles import ProfileStore


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", required=True, help="独立的本地档案目录")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("versions", help="列出合并后的版本表及来源")
    commands.add_parser("profiles", help="列出档案名称、备注和版本关联")
    save = commands.add_parser("save-version", help="新增或覆盖软件版本")
    delete = commands.add_parser("delete-version", help="删除本地版本或还原内置版本")
    for command in (save, delete):
        command.add_argument("version", metavar="版本号")
        command.add_argument("code", metavar="版本编号")
    save.add_argument("sdk", metavar="SDK版本")
    edit = commands.add_parser("save-profile", help="新增或更新同名档案，省略的字段保持原值")
    edit.add_argument("name", metavar="名称")
    edit.add_argument("--note", help="备注，空字符串表示清空")
    link = edit.add_mutually_exclusive_group()
    link.add_argument("--version", nargs=2, metavar=("版本号", "版本编号"), default=argparse.SUPPRESS)
    link.add_argument(
        "--clear-version",
        dest="version",
        action="store_const",
        const=None,
        default=argparse.SUPPRESS,
        help="解除版本关联",
    )
    commands.add_parser("delete-profile", help="删除指定档案").add_argument("name", metavar="名称")
    args = vars(parser.parse_args(argv))
    action = args.pop("action")
    try:
        store = ProfileStore(args.pop("workdir"))
        operations = {
            "versions": store.versions,
            "profiles": store.profiles,
            "save-version": store.save_version,
            "delete-version": store.delete_version,
            "save-profile": store.save_profile,
            "delete-profile": store.delete_profile,
        }
        result = operations[action](**args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except OSError:
        print("档案读写失败，请检查目录、权限和磁盘空间。", file=sys.stderr)
        return 1
    print(json.dumps(result if result is not None else {"ok": True}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

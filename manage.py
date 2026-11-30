# -*- coding: utf-8 -*-
"""心迹回声 · 运维小工具

用法（在 demo/ 目录下执行）：
  python manage.py init                 初始化数据库与管理员账号
  python manage.py set-password         交互式修改管理员密码
  python manage.py set-password --password "新的至少10位密码"
  python manage.py hash-password        生成 ADMIN_PASSWORD_HASH 用的哈希串
  python manage.py stats                查看各状态投稿数量

注意：如果使用 ADMIN_PASSWORD / ADMIN_PASSWORD_HASH 环境变量，
后台与命令行都不能覆盖密码，请直接修改环境变量后重启服务。
"""

import argparse
import getpass
import sys

from werkzeug.security import generate_password_hash

import auth
import config
from data import submissions as store


def cmd_init(_args):
    account = auth.ensure_account()
    store.init_db()
    print(f"数据目录：{config.DATA_DIR}")
    print(f"投稿数据库：{store.DB_PATH}")
    print(f"管理员账号：{account['username']}")
    print(f"当前投稿数：{store.counts()['all']}")
    print("初始化完成。")
    return 0


def cmd_set_password(args):
    if auth.password_managed_by_env():
        print("当前密码由 ADMIN_PASSWORD / ADMIN_PASSWORD_HASH 环境变量管理。")
        print("请修改环境变量后重启服务，命令行不会覆盖环境变量。")
        return 1
    password = args.password
    if password:
        if len(password) < 10:
            print("密码至少需要 10 个字符。")
            return 1
    else:
        password = getpass.getpass("新密码（至少 10 个字符）：")
        if len(password) < 10:
            print("密码至少需要 10 个字符。")
            return 1
        confirm = getpass.getpass("再次输入新密码：")
        if password != confirm:
            print("两次输入的密码不一致。")
            return 1
    auth.ensure_account()
    auth.set_password(password, username=args.username)
    print(f"密码已更新。账号：{args.username or auth.get_account()['username']}")
    print("初始密码文件（如存在）已自动删除。")
    return 0


def cmd_hash_password(args):
    password = args.password or getpass.getpass("要生成哈希的密码：")
    if len(password) < 10:
        print("密码至少需要 10 个字符。")
        return 1
    print(generate_password_hash(password))
    print("\n把上面这一串填入 ADMIN_PASSWORD_HASH 即可。")
    return 0


def cmd_stats(_args):
    counts = store.counts()
    print(f"待审核：{counts['pending']}")
    print(f"已通过 · 待发布：{counts['approved']}")
    print(f"已发布：{counts['published']}")
    print(f"已退回：{counts['rejected']}")
    print(f"合计：{counts['all']}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description="心迹回声投稿系统运维工具")
    sub = parser.add_subparsers(dest="command")

    init = sub.add_parser("init", help="初始化数据库与管理员账号")
    init.set_defaults(func=cmd_init)

    set_password = sub.add_parser("set-password", help="修改管理员密码")
    set_password.add_argument("--username", help="管理员用户名（默认读取当前配置）")
    set_password.add_argument("--password", help="非交互式指定新密码（会留在命令历史中，慎用）")
    set_password.set_defaults(func=cmd_set_password)

    hash_password = sub.add_parser("hash-password", help="生成 ADMIN_PASSWORD_HASH")
    hash_password.add_argument("--password", help="非交互式指定密码（会留在命令历史中）")
    hash_password.set_defaults(func=cmd_hash_password)

    stats = sub.add_parser("stats", help="查看投稿统计")
    stats.set_defaults(func=cmd_stats)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

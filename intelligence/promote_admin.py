"""管理员初始化脚本（运维使用，非 API）。

用法（在 intelligence 目录下）：
    .venv/Scripts/python.exe promote_admin.py <username>

规则：
- 只把「已注册」的账号提升为管理员；不创建账号、不设置或修改密码；
- 系统账号 local 不可提升；
- 没有任何接口会自动授予管理员权限，管理员只能经本脚本产生。
"""

import sys

import db
from auth import promote_admin
from errors import AppError


def main() -> int:
    if len(sys.argv) != 2 or not sys.argv[1].strip():
        print("用法: python promote_admin.py <username>")
        return 2
    username = sys.argv[1].strip()
    with db.connect() as con:
        try:
            user = promote_admin(con, username)
        except AppError as err:
            print(f"失败：{err.detail}")
            return 1
    print(f"已将账号 {user['username']} 提升为管理员（id={user['id']}，role={user['role']}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())

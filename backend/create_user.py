"""
创建用户脚本
用于在数据库中创建新用户
"""

import sys
import getpass
from database import create_user, get_user


def main():
    """主函数"""
    print("=" * 50)
    print("用户创建工具")
    print("=" * 50)
    
    # 获取用户名
    username = input("请输入用户名: ").strip()
    
    if not username:
        print("错误: 用户名不能为空")
        sys.exit(1)
    
    # 检查用户是否已存在
    if get_user(username):
        print(f"错误: 用户名 '{username}' 已存在")
        sys.exit(1)
    
    # 获取密码
    password = getpass.getpass("请输入密码: ")
    
    if not password:
        print("错误: 密码不能为空")
        sys.exit(1)
    
    # 确认密码
    password_confirm = getpass.getpass("请再次输入密码确认: ")
    
    if password != password_confirm:
        print("错误: 两次输入的密码不一致")
        sys.exit(1)
    
    # 创建用户
    try:
        if create_user(username, password):
            print(f"\n✓ 用户 '{username}' 创建成功！")
        else:
            print(f"\n✗ 用户 '{username}' 创建失败（可能用户名已存在）")
            sys.exit(1)
    except Exception as e:
        print(f"\n✗ 创建用户时发生错误: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()


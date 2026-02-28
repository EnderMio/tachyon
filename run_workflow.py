import subprocess
import os
import sys

# 你的 Codex CLI 执行命令
# 如果你的系统需要特定的 codex 路径，可以在这里修改
CMD_SUPERVISOR = 'codex --full-auto "$(cat SUPERVISOR.md)"'
CMD_WORKER = 'codex --full-auto "$(cat WORKER.md)"'

def run_agent(role, cmd):
    print(f"\n[🚀 启动] 正在唤醒 {role}...")
    try:
        # 使用 shell=True 以支持 "$(cat ...)" 这种 Shell 语法
        subprocess.run(cmd, shell=True, check=True)
        print(f"[✅ 完成] {role} 运行结束，已交出控制权。")
    except subprocess.CalledProcessError as e:
        print(f"[❌ 错误] {role} 进程非正常退出，错误码：{e.returncode}")
        print("建议检查日志后手动恢复。")
        sys.exit(1)
    except KeyboardInterrupt:
        print(f"\n[⚠️ 中断] 用户手动中止了 {role} 的运行。")
        sys.exit(1)

def human_gate():
    """
    人类验收门：在 Supervisor 制定完计划后，暂停脚本，等待人类审查。
    """
    while True:
        print("\n" + "="*60)
        print("🚦 [人类验收门 / Human-in-the-Loop]")
        print("Supervisor 刚刚更新了计划，并生成了最新的 TASK.md。")
        print("="*60)
        
        choice = input("👉 请选择下一步操作:\n"
                       "  [回车] 直接放行，让 Worker 开始干活\n"
                       "  [e]    打开 TASK.md 进行人工微调\n"
                       "  [q]    退出工作流\n"
                       "> ").strip().lower()

        if choice == '' or choice == 'y':
            print("🟢 审查通过，放行 Worker！")
            return
        elif choice == 'e':
            # 自动获取系统的默认编辑器 (默认回退到 nano 或 vim)
            editor = os.environ.get('EDITOR', 'nano' if os.name != 'nt' else 'notepad')
            print(f"正在使用 {editor} 打开 TASK.md...")
            try:
                subprocess.call([editor, 'TASK.md'])
                print("📝 文件微调完成，返回验收门。")
            except Exception as e:
                print(f"打开编辑器失败: {e}，请手动修改文件。")
            # 循环继续，再次询问用户操作
        elif choice == 'q':
            print("👋 已安全退出自动工作流，当前状态已保存在 .md 文件中。")
            sys.exit(0)
        else:
            print("⚠️ 无效输入，请按回车，或输入 e / q。")

def main():
    print("🤖 Codex Agent 半自动化工作流已启动！")
    print("随时可以按 Ctrl+C 安全中断进程。状态都持久化在 Markdown 文件中。")
    
    cycle = 1
    while True:
        print(f"\n" + "█"*60)
        print(f"🔄 第 {cycle} 轮开发周期开始")
        print("█"*60)

        # 1. Supervisor 回合：分析全局，生成任务
        run_agent("Supervisor", CMD_SUPERVISOR)

        # 2. 人类审查环节：决定是否放行或修改
        human_gate()

        # 3. Worker 回合：拿到审查过的任务，开始编码
        run_agent("Worker", CMD_WORKER)

        cycle += 1

if __name__ == "__main__":
    main()
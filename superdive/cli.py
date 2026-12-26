"""Command-line entry point for Superdive."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__
from .actions import WindowsExecutor
from .capture import ScreenSampler, capture_once
from .config import load_dotenv
from .loop import LoopResult, run_task
from .planner import MockPlanner, OpenAICompatiblePlanner
from .realtime import DEFAULT_REALTIME_MODEL, DEFAULT_REALTIME_REGION, QwenRealtimePlanner
from .safety import KillSwitch


def _default_runs_dir() -> str:
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve().parent / "runs")
    return "runs"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="superdive",
        description=f"Superdive {__version__} — Windows 准实时桌面智能体 MVP。默认只预览下一步，加 --live 才真正操作。",
    )
    parser.add_argument("--version", action="version", version="superdive " + __version__)
    parser.add_argument("--task", help="要给 Superdive 的任务，例如：打开记事本输入 hello")
    parser.add_argument("--planner", choices=("openai", "mock", "qwen_realtime"), default="openai",
                        help="openai = Chat Completions 视觉端点；qwen_realtime = 千问实时 WebSocket；mock = 离线测试")
    parser.add_argument("--base-url", default=os.environ.get("SUPERDIVE_BASE_URL", "https://api.openai.com/v1"),
                        help="OpenAI 兼容接口的 base URL，默认读 SUPERDIVE_BASE_URL")
    parser.add_argument("--model", default=os.environ.get("SUPERDIVE_MODEL", ""),
                        help="支持图片输入的模型名，默认读 SUPERDIVE_MODEL")
    parser.add_argument("--api-key-env", default="SUPERDIVE_API_KEY",
                        help="保存 API Key 的环境变量名（默认 SUPERDIVE_API_KEY）")
    parser.add_argument("--realtime-model", default=os.environ.get("SUPERDIVE_REALTIME_MODEL", DEFAULT_REALTIME_MODEL),
                        help="千问实时模型名（默认读 SUPERDIVE_REALTIME_MODEL）")
    parser.add_argument("--realtime-workspace", default=os.environ.get("SUPERDIVE_REALTIME_WORKSPACE", ""),
                        help="千问实时业务空间 ID（默认读 SUPERDIVE_REALTIME_WORKSPACE）")
    parser.add_argument("--realtime-region", default=os.environ.get("SUPERDIVE_REALTIME_REGION", DEFAULT_REALTIME_REGION),
                        help="千问实时地域：cn-beijing 或 ap-southeast-1")
    parser.add_argument("--realtime-api-key-env", default="SUPERDIVE_REALTIME_API_KEY",
                        help="保存千问实时 API Key 的环境变量名")
    parser.add_argument("--fps", type=float, default=2.0, help="后台截屏频率，0.1–10，默认 2.0")
    parser.add_argument("--max-width", type=int, default=1280, help="发给模型的截图最大宽度，默认 1280")
    parser.add_argument("--jpeg-quality", type=int, default=70, help="截图 JPEG 质量，默认 70")
    parser.add_argument("--max-steps", type=int, default=50, help="live 模式最多规划多少步，默认 50")
    parser.add_argument("--max-seconds", type=float, default=600.0, help="live 模式最长运行秒数，默认 600")
    parser.add_argument("--live", action="store_true", help="真正执行鼠标/键盘动作（默认只预览下一步，不执行）")
    parser.add_argument("--yes", action="store_true", help="配合 --live：跳过启动前的确认输入")
    parser.add_argument("--runs-dir", default=_default_runs_dir(), help="日志和可选截图保存目录，默认 ./runs")
    parser.add_argument("--keep-frames", action="store_true", help="把每一步发给模型的截图保存到 run 目录")
    parser.add_argument("--capture-test", action="store_true", help="只截取一张屏幕截图并保存，验证采集是否正常")
    return parser


def _resolve_openai_key(env_name: str) -> str:
    return os.environ.get(env_name, "").strip()


def _print_capture_test(args: argparse.Namespace) -> int:
    frame = capture_once(0, args.max_width, args.jpeg_quality)
    runs_dir = Path(args.runs_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / ("capture-test-%s.jpg" % time.strftime("%Y%m%d-%H%M%S"))
    path.write_bytes(frame.jpeg)
    print("截屏成功：")
    print("  截图尺寸：%dx%d px（JPEG %.1f KB）" % (frame.width, frame.height, len(frame.jpeg) / 1024))
    print("  实际主屏：%dx%d px" % (frame.screen_width, frame.screen_height))
    print("  鼠标位置（主屏像素）：%s" % (frame.cursor,))
    print("  鼠标位置（截图坐标）：%s" % (frame.pointer_in_screenshot(),))
    print("  画面指纹：%s" % frame.digest)
    print("  已保存：%s" % path.resolve())
    return 0


def _fmt_action(action: dict[str, Any] | None, raw: Any) -> str:
    value = action if isinstance(action, dict) else raw
    if not isinstance(value, dict):
        return "(无)"
    shown = {k: v for k, v in value.items() if k != "thought"}
    return json.dumps(shown, ensure_ascii=False)


def _finish(code: int, interactive: bool) -> int:
    if interactive:
        try:
            input("\n按回车关闭窗口...")
        except (EOFError, KeyboardInterrupt):
            print("")
    return code


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.isatty():
                # Keep the native Windows console stream, but never let prompts sit in a buffer.
                stream.reconfigure(line_buffering=True, write_through=True)
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if getattr(sys, "frozen", False):
        load_dotenv(Path(sys.executable).resolve().with_name(".env"))
    load_dotenv(Path.cwd() / ".env")
    parser = _build_parser()
    args = parser.parse_args(argv)
    interactive = False

    if args.capture_test:
        try:
            return _print_capture_test(args)
        except Exception as exc:
            print("截屏测试失败：%s: %s" % (type(exc).__name__, exc), file=sys.stderr)
            return 1
    if not args.task:
        if not (sys.stdin is not None and sys.stdin.isatty()):
            parser.error("需要 --task，或者用 --capture-test 只测试截屏")
        interactive = True
        print("Superdive %s — 交互模式" % __version__)
        try:
            task = input("请输入任务（例如：打开记事本，输入 hello）：").strip()
        except (EOFError, KeyboardInterrupt):
            print("")
            return 1
        if not task:
            print("没有输入任务，退出。")
            return _finish(1, interactive)
        args.task = task
        if args.planner == "openai":
            key = _resolve_openai_key(args.api_key_env)
            if not key or not args.model:
                print("\n还没有配置真实视觉模型（.env 里的 SUPERDIVE_API_KEY / SUPERDIVE_MODEL）。")
                try:
                    answer = input("先用离线 mock 规划器跑一次？[Y/n] ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    answer = ""
                if answer in ("", "y", "yes"):
                    args.planner = "mock"
                else:
                    print("已取消。")
                    return _finish(2, interactive)
        if not args.live:
            try:
                answer = input("要真正操作鼠标键盘吗？直接回车=只预览（推荐）；输入 live=真实执行：").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = ""
            if answer in ("live", "y", "yes"):
                args.live = True
                args.yes = True
    if not (0.1 <= args.fps <= 10.0):
        parser.error("--fps 必须在 0.1 到 10 之间")
    if not (0 <= args.jpeg_quality <= 95):
        parser.error("--jpeg-quality 必须在 0 到 95 之间")
    if args.max_steps < 1:
        parser.error("--max-steps 必须 >= 1")
    if args.max_seconds <= 0:
        parser.error("--max-seconds 必须 > 0")

    if args.planner == "mock":
        planner: Any = MockPlanner()
    elif args.planner == "qwen_realtime":
        rt_key = os.environ.get(args.realtime_api_key_env, "").strip()
        if not rt_key:
            print("没有找到千问实时配置。\n"
                  "  至少需要百炼 API Key：SUPERDIVE_REALTIME_API_KEY；业务空间 ID（SUPERDIVE_REALTIME_WORKSPACE）推荐填写，不填会走共享网关。\n"
                  "  也可以在 GUI 的「模型设置 → 千问实时音视频」里填写。\n"
                  "  没有 Key 可以先用 --planner mock 离线试跑。", file=sys.stderr)
            return _finish(2, interactive)
        planner = QwenRealtimePlanner(
            api_key=rt_key,
            workspace=args.realtime_workspace,
            model=args.realtime_model or DEFAULT_REALTIME_MODEL,
            region=args.realtime_region or DEFAULT_REALTIME_REGION,
        )
    else:
        api_key = _resolve_openai_key(args.api_key_env)
        if not api_key:
            print("没有找到 API Key。\n"
                  "  在项目根目录的 .env 里填写 SUPERDIVE_API_KEY=...（可参考 .env.example），\n"
                  "  或者在 PowerShell 里：$env:SUPERDIVE_API_KEY = '...' 后重试。\n"
                  "  没有 Key 也可以先用 --planner mock 离线试跑。", file=sys.stderr)
            return _finish(2, interactive)
        if not args.model:
            print("缺少模型名：请在 .env 设置 SUPERDIVE_MODEL，或使用 --model 参数。\n"
                  "  模型必须能接受图片输入（OpenAI 兼容的 image_url 内容块）。", file=sys.stderr)
            return _finish(2, interactive)
        planner = OpenAICompatiblePlanner(base_url=args.base_url, model=args.model, api_key=api_key)

    mode_label = "LIVE（会真的操作鼠标键盘）" if args.live else "DRY-RUN（只预览下一步，不执行）"
    print("Superdive %s" % __version__)
    print("任务：%s" % args.task)
    print("规划器：%s" % planner.name)
    print("模式：%s" % mode_label)
    print("采样：%.1f fps ｜ 最大宽度 %d px ｜ JPEG 质量 %d" % (args.fps, args.max_width, args.jpeg_quality))

    if args.live:
        print("\nLIVE 模式会真的移动鼠标和敲键盘。")
        print("  连按两次 Esc 急停（当前模型调用返回后立即生效）；也可以 Ctrl+C 中断终端。")
        print("  不要用它操作付款、密码、删除等敏感内容；出问题请立即按 Esc 两次或切走窗口。")
        if not args.yes:
            try:
                answer = input("确认开始？请输入 yes 后回车：").strip().lower()
            except EOFError:
                answer = ""
            if answer != "yes":
                print("已取消，未执行任何操作。")
                return _finish(1, interactive)
    print("")

    run_dir = Path(args.runs_dir) / time.strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "steps.jsonl"
    try:
        (run_dir / "run.json").write_text(json.dumps({
            "task": args.task, "model": planner.name, "preview": not args.live,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "app_version": __version__,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass

    def on_step(event: dict[str, Any]) -> None:
        frame = event["frame"]
        record = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "step": event["step"],
            "frame_index": frame.index,
            "frame_size": [frame.width, frame.height],
            "screen_size": [frame.screen_width, frame.screen_height],
            "cursor": list(frame.cursor),
            "action": event.get("action"),
            "action_raw": event.get("action_raw"),
            "result": event.get("result", ""),
            "error": event.get("error"),
            "error_details": event.get("error_details"),
        }
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        if args.keep_frames:
            (run_dir / ("step-%02d.jpg" % event["step"])).write_bytes(frame.jpeg)
        error = event.get("error")
        if error and event.get("action_raw") is None:
            print("[%02d] 模型错误：%s" % (event["step"], error))
            return
        thought = ""
        action = event.get("action") or event.get("action_raw")
        if isinstance(action, dict):
            thought = str(action.get("thought", ""))
        print("[%02d] 画面 %dx%d（第 %d 帧，实际主屏 %dx%d，指针 %s）" % (
            event["step"], frame.width, frame.height, frame.index, frame.screen_width, frame.screen_height,
            frame.pointer_in_screenshot()))
        if thought:
            print("     想法：%s" % thought)
        print("     动作：%s" % _fmt_action(event.get("action"), event.get("action_raw")))
        if error and event.get("action_raw") is not None:
            print("     错误：%s" % error)
            hint = (event.get("error_details") or {}).get("hint") if isinstance(event.get("error_details"), dict) else ""
            if hint:
                print("     建议：%s" % hint)
        print("     结果：%s" % event.get("result", ""))

    sampler = ScreenSampler(fps=args.fps, max_width=args.max_width, jpeg_quality=args.jpeg_quality)
    kill_switch: KillSwitch | None = None
    sampler.start()
    try:
        if args.live:
            kill_switch = KillSwitch()
            kill_switch.start()
        result: LoopResult = run_task(
            args.task,
            planner,
            sampler,
            executor=WindowsExecutor() if args.live else None,
            dry_run=not args.live,
            max_steps=args.max_steps,
            max_seconds=args.max_seconds,
            stop_event=kill_switch.stop_event if kill_switch is not None else None,
            on_step=on_step,
        )
    except KeyboardInterrupt:
        print("\n已收到 Ctrl+C，中断。")
        print("日志：%s" % log_path.resolve())
        return _finish(130, interactive)
    finally:
        sampler.stop()
        if kill_switch is not None:
            kill_switch.stop()
        close = getattr(planner, "close", None)
        if callable(close):
            close()

    print("")
    if result.status == "done":
        print("完成（%d 步，%.1fs）：%s" % (result.steps, result.elapsed, result.message))
        print("日志：%s" % log_path.resolve())
        return _finish(0, interactive)
    if result.status == "preview":
        print("预览结束：没有执行任何鼠标/键盘动作。")
        print(" —— 这只代表模型建议的下一步。确认没问题后加 --live 才会真正执行。")
        print("日志：%s" % log_path.resolve())
        return _finish(0, interactive)
    if result.status == "stopped":
        print("已急停（%d 步，%.1fs）。%s" % (result.steps, result.elapsed, result.message))
        print("日志：%s" % log_path.resolve())
        return _finish(130, interactive)
    if result.status in ("paused", "needs_confirmation", "blocked", "unverified"):
        label = {"paused": "已暂停", "needs_confirmation": "等你确认", "blocked": "遇到阻碍",
                 "unverified": "结果待核实"}[result.status]
        print(f"{label}：{result.message}")
        print("本次 CLI 运行已结束。可在窗口版中修改要求、确认操作并接续任务。")
        print("日志：%s" % log_path.resolve())
        return _finish(1, interactive)
    if result.status == "timeout":
        print("超时停止（%d 步）：%s" % (result.steps, result.message))
        print("日志：%s" % log_path.resolve())
        return _finish(1, interactive)
    if result.status == "max_steps":
        print("达到最大步数停止（%d 步）。" % result.steps)
        print("日志：%s" % log_path.resolve())
        return _finish(1, interactive)
    if result.status == "stalled":
        print("已停止：%s" % result.message)
        print("日志：%s" % log_path.resolve())
        return _finish(1, interactive)
    print("出错：%s" % result.message)
    if "模型调用失败" in result.message:
        print("提示：检查 .env 里的 SUPERDIVE_BASE_URL / SUPERDIVE_MODEL / SUPERDIVE_API_KEY，"
              "并确认模型支持图片输入。")
    print("日志：%s" % log_path.resolve())
    return _finish(1, interactive)


if __name__ == "__main__":
    raise SystemExit(main())

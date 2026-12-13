import errno
import json
import os
import sys
from argparse import ArgumentParser
from ipaddress import IPv4Address
from pathlib import Path

from pipeline import archives, colab, finish, geometry, hull, printing, workflow
from pipeline.workflow import Job, Options, installed


def serve_host(override: str | None) -> str:
    """Keep an installation's network choice separate from its model libraries."""
    host = override if override is not None else os.getenv("FORMA_HOST")
    if host is None:
        try:
            host = (workflow.ROOT / ".runtime" / "serve-host").read_text(encoding="ascii").strip()
        except FileNotFoundError:
            host = "127.0.0.1"
    return "127.0.0.1" if host == "localhost" else str(IPv4Address(host))


def main():
    parser = ArgumentParser(description="Forma · 造物工坊（Stable Diffusion → Blender）")
    commands = parser.add_subparsers(dest="command")
    serve = commands.add_parser("serve", help="启动造物工坊（默认）")
    serve.add_argument(
        "--host", metavar="IP", help="监听 IPv4 地址。0.0.0.0 允许所有网卡访问，127.0.0.1 仅限本机"
    )
    serve.add_argument("--port", default=8765, type=int)
    doctor = commands.add_parser("doctor", help="检查运行环境和模型文件")
    doctor.add_argument("--views", action="store_true", help="仅检查三视图建模环境")
    commands.add_parser("colab-check", help="检测 H3 保存的算力连接及模型，不提交任务")
    retrieve = commands.add_parser("retrieve", help="取回已确认的 Colab 任务结果，不重新提交")
    retrieve.add_argument("job_id")
    views = commands.add_parser("views", help="从正面、右侧和俯视图在本机重建外形")
    views.add_argument("front", type=Path)
    views.add_argument("right", type=Path)
    views.add_argument("top", type=Path)
    views.add_argument("--resolution", type=int, choices=hull.RESOLUTIONS, default=128)
    views.add_argument("--check", action="store_true", help="只检查三个方向的兼容性，不保存任务")
    views.add_argument("--name", default="三视图模型")
    inspect = commands.add_parser("inspect", help="检查已生成 GLB 的尺寸和分离部件")
    inspect.add_argument("job_id")
    inspect.add_argument("--mm", type=float, help="按最长边预估薄处筛查尺寸，单位毫米")
    inspect.add_argument("--wall", type=float, help="指定疑似薄处的筛查阈值，单位毫米")
    refine = commands.add_parser("finish", help="保留选中部件、调整尺寸并创建新版本")
    refine.add_argument("job_id")
    refine.add_argument("--mm", type=float, required=True, help="目标尺寸（毫米）")
    refine.add_argument(
        "--axis", choices=["max", "x", "y", "z"], default="max", help="默认按最长边等比换算"
    )
    refine.add_argument("--pose", choices=list(finish.POSES), default="upright")
    refine.add_argument(
        "--ratio", choices=[100, 50, 25], type=int, default=100, help="主体三角面保留百分比"
    )
    refine.add_argument("--keep", nargs="+", type=int, help="保留的部件序号，从 1 开始，默认全部")
    refine.add_argument(
        "--base-mm", type=float, help="按裁前尺寸从底部切平并封底，完成后保持目标尺寸（毫米）"
    )
    refine.add_argument("--wall", type=float, help="生成后复核自交及薄处，单位毫米")
    refine.add_argument(
        "--texture",
        type=int,
        choices=[1024, 2048],
        default=0,
        help="将顶点色烘焙为 1K 或 2K 基础色贴图",
    )
    refine.add_argument("--print-files", action="store_true", help="同时生成几何 3MF 和 STL")
    refine.add_argument(
        "--bed", nargs=3, metavar=("X", "Y", "Z"), type=float, help="可用空间参考，单位毫米"
    )
    for command in (inspect, refine):
        command.add_argument(
            "--repair", action="store_true", help="检查并规划修复，finish 时执行修复"
        )
        command.add_argument(
            "--max-hole-mm", type=float, help="候选洞口包围盒对角线最大毫米数，默认 4"
        )
    fill = refine.add_mutually_exclusive_group()
    fill.add_argument(
        "--fill", nargs="+", metavar="ID", help="仅填补指定边界，ID 来自 inspect --repair"
    )
    fill.add_argument(
        "--fill-all", action="store_true", help="填补跨度上限内所有可处理边界，请先确认没有设计开口"
    )
    run = commands.add_parser("run", help="从提示词、参考图或网格生成模型")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--prompt", help="中文或英文描述")
    source.add_argument("--image", type=Path, help="PNG / JPEG / WebP")
    source.add_argument("--mesh", type=Path, help="导入带顶点色的 PLY 或 Forma ZIP")
    source.add_argument("--from-job", help="从已有任务编号继续，新建版本")
    run.add_argument(
        "--start",
        choices=["cutout", "reconstruct", "blender"],
        help="从抠图、重建或仅 Blender 导出继续",
    )
    run.add_argument("--review", action="store_true", help="在抠图后暂停，保留蒙版供检查")
    run.add_argument(
        "--reconstruction",
        choices=["local", "colab"],
        default="local",
        help="TripoSR 重建位置，选择 colab 将上传抠图",
    )
    run.add_argument(
        "--mode",
        choices=["tripo", "quick", "image"],
        default=None,
        help="三维重建、快速轮廓或仅生成参考图",
    )
    run.add_argument("--resolution", type=int, default=None, choices=[96, 128, 192, 256])
    run.add_argument(
        "--candidates",
        type=int,
        choices=[1, 2, 3, 4],
        default=1,
        help="仅生成参考图时可一次生成 2 至 4 张",
    )
    run.add_argument(
        "--candidate", type=int, choices=[1, 2, 3, 4], help="从候选记录的第几张图开始抠图"
    )
    run.add_argument("--seed", type=int, help="留空随机")
    run.add_argument("--provider", choices=["local", "colab"], default="local", help="文字生图位置")
    run.add_argument("--engine", choices=list(colab.MODELS), help="Colab 模型，默认 sdxl")
    run.add_argument("--cfg", type=float, help="Colab 提示词引导强度，默认 7")
    run.add_argument("--steps", type=int, help="采样步数，本地默认 6，Colab 默认 25")
    run.add_argument("--negative", default="")
    run.add_argument("--no-style", action="store_true", help="关闭自动添加的单物体白底提示词")
    save = commands.add_parser("backup", help="打包已保存的本地记录，包含输入和备注")
    save.add_argument("archive", type=Path, help="新备份文件，例如 records.forma.zip")
    save.add_argument("--from-job", metavar="ID", help="仅备份与这一条同源的全部记录")
    verify = commands.add_parser("verify-backup", help="只读检查本地备份的文件、摘要和来源")
    verify.add_argument("archive", type=Path)
    restore = commands.add_parser("restore", help="将自己的可信备份恢复到新目录")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--to", type=Path, required=True, help="新的记录库目录，不合并原库")
    for command in (serve, save, run, inspect, refine, retrieve, views):
        command.add_argument("--library", type=Path, help="使用指定的本地记录库，默认 runs/")
    args = parser.parse_args()
    selected = getattr(args, "library", None)
    if selected and (not selected.is_dir() or selected.is_symlink()):
        parser.error("请指定已有的本地记录库目录。")
    runs = selected.resolve() if selected else workflow.RUNS
    if args.command in ("backup", "verify-backup", "restore"):
        try:
            if args.command == "backup":
                result = archives.backup(runs, args.archive, key=args.from_job)
                print(f"已保存私用备份 {args.archive}，含提示词、输入和备注，请妥善保管。")
            elif args.command == "verify-backup":
                result = archives.verify(args.archive)
                print("记录关系和 SHA-256 摘要校验通过。")
            else:
                result = archives.restore(args.archive, args.to)
                print(f"已恢复到独立记录库 {args.to}，原记录保持不变。")
            print(
                f"{result['jobs']} 条记录 · {result['files']} 个文件 · {result['bytes'] / 1024**2:.2f} MiB"
            )
        except (ValueError, OSError) as exc:
            print(f"记录库操作失败，{exc}", file=sys.stderr)
            return 1
        return 0
    if args.command == "doctor":
        status = installed()
        if args.views:
            status = {key: status[key] for key in ("Blender", "IS-Net", "三视图")}
        for key, ok in status.items():
            print("✓" if ok else "缺少", key)
        print("✓" if printing.studio_path() else "未检测到", "Bambu Studio（可选）")
        return int(not all(status.values()))
    if args.command == "colab-check":
        try:
            result = colab.check()
        except colab.ColabError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        engines = result["engines"]
        for key, label in colab.MODELS.items():
            print("✓" if engines[key] else "未就绪", label)
        print("✓" if result["tripo"] else "未就绪", "TripoSR")
        return int(not any(engines.values()) and not result["tripo"])
    if args.command == "views":
        try:
            images = hull.cutouts((args.front, args.right, args.top))
            _, report = hull.prepare(images, args.resolution)
            print("采样网格", " × ".join(map(str, report["grid"])))
            for label, coverage in zip(hull.LABELS, report["coverage"], strict=True):
                print(f"{label}轮廓相容面积 {coverage:.1%}")
            if not args.check:
                job = Job(
                    Options(mode="hull", resolution=args.resolution),
                    images,
                    args.name.strip()[:80] or "三视图模型",
                    root=runs,
                )
                print(job.folder, flush=True)
                job.execute()
                print(f"已完成三视图重建，文件保存在 {job.folder}")
        except (ValueError, RuntimeError, OSError) as exc:
            print(f"三视图处理失败，{exc}", file=sys.stderr)
            return 1
        return 0
    if args.command == "retrieve":
        folder = runs / args.job_id
        if (
            not workflow.ID_RE.fullmatch(args.job_id)
            or folder.is_symlink()
            or (folder / "job.json").is_symlink()
            or not (folder / "job.json").is_file()
        ):
            parser.error("请指定有效的原任务编号。")
        try:
            previous = workflow.read_job(folder)
            if previous["id"] != args.job_id:
                raise ValueError("原任务记录无效。")
            job = Job.retrieve(previous, root=runs)
            print(job.folder, flush=True)
            job.execute()
            print(f"原任务结果已取回，文件保存在 {job.folder}")
        except (ValueError, RuntimeError, OSError) as exc:
            print(f"取回失败，{exc}", file=sys.stderr)
            return 1
        return 0
    if args.command in ("inspect", "finish"):
        if not workflow.ID_RE.fullmatch(args.job_id):
            parser.error("请指定有效的任务编号。")
        try:
            folder = runs / args.job_id
            prior = workflow.read_job(folder)
            source = finish.validate_source(prior, folder)
            model = geometry.read_glb(source)
            result = geometry.analyze(model)
            if not args.repair and (
                args.max_hole_mm is not None
                or getattr(args, "fill", None)
                or getattr(args, "fill_all", False)
            ):
                parser.error("指定补洞参数时需配合 --repair。")
            limit = args.max_hole_mm if args.max_hole_mm is not None else 4
            print(f"部件 {len(result['parts'])} 个，三角面 {result['triangles']:,} 个")
            for p in result["parts"]:
                print(
                    f"部件 {p['id'] + 1}  顶点 {p['vertices']:,}  三角面 {p['triangles']:,}  {'封闭' if p['closed'] else '需检查'}"
                )
            if args.command == "inspect":
                mm = (
                    args.mm
                    if args.mm is not None
                    else max(prior.get("result", {}).get("dimensions_mm", [80]))
                )
                if args.repair:
                    _, result["repair"] = finish.check_repair(
                        model,
                        result,
                        {
                            "digest": result["digest"],
                            "keep": list(range(len(result["parts"]))),
                            "mm": mm,
                            "repair": {"max_mm": limit},
                        },
                        preview=True,
                    )
                if args.wall is not None:
                    from pipeline import audit

                    detail = audit.check(
                        source,
                        {
                            "digest": result["digest"],
                            "keep": list(range(len(result["parts"]))),
                            "mm": mm,
                            "wall": args.wall,
                        },
                        workflow.BLENDER,
                    )
                    detail.pop("flags")
                    result["audit"] = {**detail, "max_mm": mm}
                elif args.mm is not None and not args.repair:
                    parser.error("用于精细检查的 --mm 需配合 --wall 或 --repair。")
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            keep = [i - 1 for i in args.keep] if args.keep else list(range(len(result["parts"])))
            values = {
                "digest": result["digest"],
                "keep": keep,
                "mm": args.mm,
                "axis": args.axis,
                "pose": args.pose,
                "ratio": args.ratio,
                "package": args.print_files,
                "bed": args.bed,
                "texture": args.texture,
                "wall": args.wall,
                "base_mm": args.base_mm,
            }
            if args.repair:
                values["repair"] = {"max_mm": limit, "fill": args.fill or []}
                _, proof = finish.check_repair(model, result, values, preview=True)
                if args.fill_all:
                    values["repair"]["fill"] = [h["id"] for h in proof["holes"] if not h["reason"]]
                    _, proof = finish.check_repair(model, result, values, preview=True)
                values["repair"]["signature"] = proof["signature"]
            job = Job.refine(prior, values, root=runs)
            print(job.folder, flush=True)
            job.execute()
            print(json.dumps(job.data["result"], ensure_ascii=False, indent=2))
        except (ValueError, RuntimeError, OSError) as exc:
            print(f"模型处理失败，{exc}", file=sys.stderr)
            return 1
        return 0
    if args.command == "run":
        if args.mesh and args.mode:
            parser.error("--mesh 会直接进入 Blender，无需指定 --mode。")
        if bool(args.from_job) != bool(args.start):
            parser.error("--from-job 和 --start 必须一起使用。")
        if args.candidate is not None and (not args.from_job or args.start != "cutout"):
            parser.error("选图请用 --from-job 编号 --start cutout --candidate 序号。")
        if args.from_job and (
            args.candidates != 1
            or not workflow.ID_RE.fullmatch(args.from_job)
            or args.engine
            or args.cfg is not None
            or args.seed is not None
            or args.steps is not None
            or args.negative
            or args.no_style
            or args.provider != "local"
        ):
            parser.error("请指定有效的原任务编号，继续任务时无需生图参数。")
        o = Options(
            args.prompt or "",
            "mesh" if args.mesh else args.mode or "tripo",
            args.seed,
            args.steps,
            args.resolution or 128,
            args.negative,
            not args.no_style,
            provider=args.provider,
            engine=args.engine,
            cfg=args.cfg,
            reconstruction=args.reconstruction,
            review=args.review,
            candidates=args.candidates,
        )
        path = args.mesh or args.image
        if path and not path.is_file():
            parser.error(f"未找到输入文件 {path}")
        try:
            if args.from_job:
                prev = workflow.read_job(runs / args.from_job)
                if prev.get("id") != args.from_job:
                    raise ValueError("原任务记录无效。")
                job = Job.resume(
                    prev,
                    args.start,
                    mode=args.mode,
                    resolution=args.resolution,
                    reconstruction=args.reconstruction,
                    review=args.review,
                    candidate=args.candidate,
                    root=runs,
                )
            else:
                job = Job(o, path, path.name if path else "", root=runs)
            print(job.folder, flush=True)
            job.execute()
            for item in job.data.get("candidates", []):
                print(f"候选 {item['index']} · 种子 {item['seed']} · {item['file']}")
            if job.data["status"] == "review":
                print(
                    f"抠图待检查，可在页面继续或使用 ./studio run --from-job {job.folder.name} --start {'blender' if job.opts.mode == 'quick' else 'reconstruct'}"
                )
            print(f"用时 {job.data['elapsed']:.1f} 秒，文件已保存到 {job.folder}")
        except (ValueError, RuntimeError, OSError) as e:
            print(f"任务失败，{e}", file=sys.stderr)
            return 1
        return 0
    from pipeline.server import serve_local

    port = getattr(args, "port", 8765)
    if not 1 <= port <= 65535:
        parser.error("端口必须在 1 到 65535 之间。")
    try:
        host = serve_host(getattr(args, "host", None))
    except (ValueError, OSError):
        parser.error("请检查 --host、FORMA_HOST 或 .runtime/serve-host，填写单个 IPv4 地址。")
    try:
        serve_local(port, host=host, runs=runs)
    except OSError as exc:
        if exc.errno == errno.EADDRNOTAVAIL:
            parser.error(f"本机没有可用的地址 {host}，请检查 --host。")
        if exc.errno != errno.EADDRINUSE:
            raise
        address = "127.0.0.1" if host == "0.0.0.0" else host
        print(
            f"端口 {port} 已占用。如果工作台已经运行，直接访问 http://{address}:{port}/ 即可。"
            "也可用 ./studio serve --port 指定其他端口。",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

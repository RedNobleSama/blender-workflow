"""Forma studio with a configurable IPv4 listener and a single CPU worker."""

import json
import os
import secrets
import socket
import subprocess
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from ipaddress import IPv4Address, ip_address
from pathlib import Path
from threading import BoundedSemaphore, RLock

from flask import Flask, abort, jsonify, render_template, request, send_file, send_from_directory
from werkzeug.exceptions import HTTPException, NotFound, UnprocessableEntity

from . import (
    archives,
    audit,
    colab,
    finish,
    geometry,
    hull,
    library,
    prepare,
    printing,
    recovery,
    repair,
    slicing,
    trials,
)
from .workflow import BLENDER, ID_RE, ROOT, RUNS, Job, Options, installed, read_job


def _on_desktop():
    # Only the direct loopback peer can open programs in the server's desktop session.
    try:
        return ip_address(request.remote_addr).is_loopback
    except ValueError:
        return False


def create_app(runs: Path = RUNS, *, host: str = "127.0.0.1"):
    app = Flask(
        __name__, static_folder=str(ROOT / "static"), template_folder=str(ROOT / "templates")
    )
    app.config["MAX_CONTENT_LENGTH"] = 33 * 1024**2
    host = str(IPv4Address(host))
    names = {"localhost", "127.0.0.1", host}
    if host == "0.0.0.0":
        machine = socket.gethostname().lower()
        names.update((machine, machine.split(".")[0] + ".local"))
    else:
        app.config["TRUSTED_HOSTS"] = sorted(names)
    runs.mkdir(parents=True, exist_ok=True)
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workflow")
    slots = BoundedSemaphore(5)
    pending = {}
    queue_lock = RLock()
    analyze_lock = RLock()
    annotation_lock = RLock()
    audit_slot = BoundedSemaphore(1)
    backup_slot = BoundedSemaphore(1)
    slice_slot = BoundedSemaphore(1)
    trial_lock = RLock()
    reference_slot = BoundedSemaphore(1)
    token = secrets.token_urlsafe(24)

    @app.before_request
    def protect():
        # A wildcard listener receives the actual interface IP in Host, including
        # addresses assigned after startup. Do not trust arbitrary DNS names.
        if host == "0.0.0.0":
            name = request.host.partition(":")[0].lower()
            if name not in names:
                try:
                    IPv4Address(name)
                except ValueError:
                    abort(400, "请使用运行 Forma 的电脑的 IPv4 地址访问。")
        if request.method == "POST" and request.headers.get("X-Studio") != token:
            abort(403, "请刷新工作台页面后再试。")
        if request.endpoint in {"open_blend", "open_bambu"} and not _on_desktop():
            abort(403, "远程访问时请下载文件，在自己的设备上打开。")

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
            "worker-src 'self' blob:; connect-src 'self' blob: data:; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'"
        )
        if request.path == "/" or request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def error(e):
        detail = (
            "图片请控制在 18 MiB 以内，网格或 ZIP 请控制在 32 MiB 以内。"
            if e.code == 413 and request.method == "POST"
            else e.description
        )
        return jsonify(error=detail), e.code

    def get_job(key):
        path = runs / key / "job.json"
        if (
            not ID_RE.fullmatch(key)
            or path.parent.is_symlink()
            or path.is_symlink()
            or not path.is_file()
        ):
            abort(404, "找不到该任务。")
        try:
            state = read_job(runs / key)
            if state.get("id") != key:
                abort(404, "任务记录无效。")
            library.check_record(state)
        except (
            OSError,
            ValueError,
            KeyError,
            AttributeError,
            TypeError,
            RecursionError,
            OverflowError,
        ):
            abort(422, "任务记录无法读取，已保留原文件。请检查该编号的 job.json 或从备份恢复。")
        state["annotation"] = library.annotation(runs / key)
        state.pop("can_retrieve", None)
        if receipt := recovery.load(runs / key, state):
            state["can_retrieve"] = recovery.public(receipt, state)
        with queue_lock:
            if key in pending and state["status"] in {"queued", "running"}:
                state["can_cancel"] = True
                state["stopping"] = pending[key][0].cancel_event.is_set()
                if state["status"] == "queued":
                    state["ahead"] = list(pending).index(key)
        return state

    @app.get("/")
    def index():
        return render_template(
            "index.html",
            token=token,
            separate_library=runs.resolve() != RUNS.resolve(),
            remote=not _on_desktop(),
        )

    def history_summary(key, job):
        # Search all versions, including parents outside the initial 60.
        # Keep mesh reports and potentially long selection lists off this path.
        fields = (
            "id",
            "created",
            "title",
            "annotation",
            "parent",
            "status",
            "options",
            "files",
            "resume_from",
            "can_retrieve",
            "retrieval",
            "hull",
            "choice",
            "mask",
            "progress",
            "activity",
            "stage",
            "stopping",
            "ahead",
        )
        record = {k: job[k] for k in fields if k in job}
        record["size_bytes"], record["file_sizes"] = library.inventory(runs / key, job["files"])
        if canvas_name := job.get("canvas", {}).get("name"):
            record["canvas_name"] = canvas_name
        if result := job.get("result"):
            record["dimensions_mm"] = result.get("dimensions_mm")
            record["closed"] = result.get("closed")
        if "model.stl" in job["files"] and (runs / key / trials.NAME).exists():
            record["trials"] = trials.summary(runs / key, job)
        record["triangles"] = job.get("stats", {}).get("triangles")
        if "finish" in job:
            record["finish"] = {
                k: job["finish"].get(k)
                for k in ("mm", "axis", "ratio", "package", "texture", "base_mm")
            }
        return record

    @app.get("/api/jobs")
    def history():
        ids = sorted(
            (
                d.name
                for d in runs.iterdir()
                if ID_RE.fullmatch(d.name)
                and not d.is_symlink()
                and not (d / "job.json").is_symlink()
                and (d / "job.json").is_file()
            ),
            reverse=True,
        )
        full = request.args.get("scope") == "history"
        recent = []
        skipped = []
        for key in ids:
            try:
                job = get_job(key)
                recent.append(history_summary(key, job) if full else job)
            except (NotFound, UnprocessableEntity, OSError):
                # A damaged or concurrently moved record must not take down
                # the rest of the library. Never modify it on a read.
                skipped.append(key)
            if not full and len(recent) >= 60:
                break
        recent.sort(key=lambda j: j["created"], reverse=True)
        return jsonify(
            jobs=recent,
            skipped=skipped,
            installed=installed(),
            bambu=printing.studio_path() is not None,
        )

    @app.get("/api/jobs/<key>")
    def status(key):
        return jsonify(get_job(key))

    @app.post("/api/jobs/<key>/annotation")
    def annotate(key):
        request.max_content_length = library.MAX_ANNOTATION
        if request.content_length and request.content_length > library.MAX_ANNOTATION:
            abort(400, "请缩短名称或备注。")
        get_job(key)
        try:
            with annotation_lock:
                data = library.update(runs / key, request.get_json(silent=True))
            return jsonify(annotation=data)
        except library.Conflict as exc:
            abort(409, str(exc))
        except (ValueError, RecursionError) as exc:
            abort(400, str(exc) if isinstance(exc, ValueError) else "请检查版本信息。")
        except OSError:
            abort(500, "本地保存失败，请检查目录权限和磁盘空间。")

    @app.post("/api/jobs/<key>/backup")
    def backup(key):
        get_job(key)
        if request.content_length or request.form or request.files:
            abort(400, "备份请求无需上传文件或参数。")
        if not backup_slot.acquire(blocking=False):
            abort(429, "正在准备另一份备份，请稍后再试。")
        try:
            # The response owns the stream after send_file. Discard incomplete ZIPs.
            bundle = tempfile.SpooledTemporaryFile(max_size=8 * 1024**2, mode="w+b")  # noqa: SIM115
            try:
                stats = archives.write(runs, bundle, key=key, limit=archives.BROWSER_LIMIT)
                length = bundle.tell()
                bundle.seek(0)
                result = send_file(
                    bundle,
                    mimetype="application/zip",
                    as_attachment=True,
                    download_name=f"forma-{key}.forma.zip",
                )
                result.content_length = length
                result.headers["X-Forma-Records"] = str(stats["jobs"])
                return result
            except BaseException:
                bundle.close()
                raise
        except ValueError as exc:
            abort(400, str(exc))
        except OSError:
            abort(500, "本地备份失败，请检查记录和可用空间。")
        finally:
            backup_slot.release()

    @app.post("/api/colab/check")
    def check_colab():
        try:
            return jsonify(colab.check())
        except colab.ColabError as e:
            return jsonify(ok=False, error=str(e)), 503

    @app.get("/api/colab/notebook")
    def notebook():
        names = {
            "image": "Generate_Reference.ipynb",
            "3d": "Generate_3D.ipynb",
            "h3": "H3_Forma.ipynb",
        }
        kind = request.args.get("kind", "image")
        if kind not in names:
            abort(404)
        return send_from_directory(ROOT / "colab", names[kind], as_attachment=True)

    def form_options():
        f = request.form
        if len(f.getlist("candidates")) > 1:
            abort(400, "请只选择一个候选数量。")
        try:
            return Options(
                prompt=f.get("prompt", ""),
                negative=f.get("negative", ""),
                seed=int(f["seed"]) if f.get("seed") else None,
                steps=int(f["steps"]) if f.get("steps") else None,
                mode=f.get("mode", "tripo"),
                resolution=int(f.get("resolution", 128)),
                style=f.get("style", "1") != "0",
                provider=f.get("provider", "local"),
                engine=f.get("engine"),
                reconstruction=f.get("reconstruction", "local"),
                cfg=float(f["cfg"]) if f.get("cfg") else None,
                review=f.get("review") == "1",
                candidates=int(f.get("candidates", 1)),
            )
        except ValueError:
            abort(400, "请检查种子、候选数量、采样步数、引导强度和网格分辨率。")

    @app.post("/api/colab/recipe")
    def recipe():
        opts = form_options()
        if (
            opts.provider != "colab"
            or request.files
            or request.form.get("parent")
            or opts.candidates != 1
        ):
            abort(400, "请使用文字描述生成 Colab 参数。")
        try:
            opts.validate(False)
            response = jsonify(opts.recipe())
        except (ValueError, RuntimeError) as exc:
            abort(400, str(exc))
        response.headers["Content-Disposition"] = "attachment; filename=forma-recipe.json"
        return response

    def enqueue(factory):
        if not slots.acquire(blocking=False):
            abort(429, "队列已满，请等前面的任务完成。")
        try:
            try:
                job = factory()
            except (ValueError, colab.ColabError) as exc:
                abort(400, str(exc))
            key = job.folder.name

            def finished(_future):
                with queue_lock:
                    pending.pop(key, None)
                    slots.release()

            with queue_lock:
                future = pool.submit(job.execute)
                pending[key] = (job, future)
                future.add_done_callback(finished)
        except Exception:
            slots.release()
            raise
        return jsonify(get_job(key)), 202

    def layout_param():
        values = request.form.getlist("canvas")
        if len(values) > 1:
            abort(400, "请只提交一份画布布局。")
        return values[0] if values else None

    @app.post("/api/jobs")
    def create():
        def new_job():
            f = request.form
            upload = request.files.get("image")
            parent = f.get("parent", "")
            source, title = None, ""
            mesh = request.files.get("mesh")
            opts = form_options()
            if opts.mode == "hull":
                abort(400, "请从三视图入口选择正面、右侧和俯视图。")
            if "candidate" in f:
                abort(400, "请从候选记录中选择一张图片开始建模。")
            if mesh or opts.mode == "mesh":
                if not mesh or parent or upload or f.get("mode", "mesh") != "mesh":
                    abort(400, "请单独上传带顶点色的 PLY 或 Forma ZIP。")
                opts.mode = "mesh"
                source, title = mesh.stream, Path(mesh.filename).name[:120]
            elif parent:
                if upload:
                    abort(400, "请只选一张参考图。")
                prev = get_job(parent)
                if prev["options"].get("candidates", 1) > 1:
                    abort(400, "请明确选择一张候选图，再从抠图开始。")
                if (runs / parent / "source.png").is_symlink():
                    abort(400, "原任务缺少可用的参考图。")
                if "source.png" not in prev["files"]:
                    abort(400, "参考图尚未生成。")
                source, title = runs / parent / "source.png", prev["title"]
            elif upload:
                if upload.stream.seek(0, 2) > 18 * 1024**2:
                    abort(413)
                upload.stream.seek(0)
                source, title = upload.stream, Path(upload.filename).name[:120]
            try:
                fill = int(f.get("fill", 85))
            except ValueError:
                abort(400, "主体占比应为 55 到 95 之间的整数。")
            if "fill" in f and (len(f.getlist("fill")) != 1 or opts.mode not in ("quick", "tripo")):
                abort(400, "只有抠图节点可以设置一个主体占比。")
            return Job(opts, source, title, parent, root=runs, fill=fill, layout=layout_param())

        return enqueue(new_job)

    @app.post("/api/jobs/<key>/retrieve")
    def retrieve(key):
        request.max_content_length = 128
        if request.args or request.get_json(silent=True) != {}:
            abort(400, "取回仅使用原任务回执，无需提交参数。")
        with queue_lock:
            previous = get_job(key)
            if any(job.receipt and job.data["parent"] == key for job, _ in pending.values()):
                abort(409, "原任务的取回操作已在队列中。")
            return enqueue(lambda: Job.retrieve(previous, root=runs))

    @app.post("/api/jobs/<key>/continue")
    def continue_job(key):
        def from_previous():
            prev = get_job(key)
            f = request.form
            if (
                set(f)
                - {
                    "start",
                    "mode",
                    "resolution",
                    "reconstruction",
                    "review",
                    "fill",
                    "candidate",
                    "canvas",
                }
                or any(len(f.getlist(k)) != 1 for k in f)
                or set(request.files) - {"mask"}
                or len(request.files.getlist("mask")) > 1
            ):
                abort(400, "请仅提交该步骤的参数。")
            try:
                resolution = int(f["resolution"]) if "resolution" in f else None
                candidate = int(f["candidate"]) if "candidate" in f else None
                fill = int(f["fill"]) if "fill" in f else None
            except ValueError:
                abort(400, "请选择有效的候选图、网格分辨率和主体占比。")
            mask = request.files.get("mask")
            return Job.resume(
                prev,
                f.get("start", ""),
                root=runs,
                mode=f.get("mode"),
                resolution=resolution,
                reconstruction=f.get("reconstruction", "local"),
                review=f.get("review") == "1",
                mask=mask.stream if mask is not None else None,
                fill=fill,
                candidate=candidate,
                layout=layout_param(),
            )

        return enqueue(from_previous)

    @app.get("/api/jobs/<key>/inspect")
    def inspect_model(key):
        job = get_job(key)
        try:
            with analyze_lock:
                path = finish.validate_source(job, runs / key)
                return jsonify(geometry.analyze(geometry.read_glb(path), preview=True))
        except ValueError as exc:
            abort(400, str(exc))

    @app.get("/api/repair/example")
    def repair_example():
        return send_file(
            BytesIO(repair.example()),
            mimetype="application/octet-stream",
            as_attachment=True,
            download_name="forma-ring.ply",
        )

    @app.get("/api/views/example/<view>")
    def example_view(view):
        if view not in hull.NAMES:
            abort(404, "未知的三视图方向。")
        image = BytesIO()
        hull.example(view).save(image, format="PNG")
        image.seek(0)
        return send_file(image, mimetype="image/png")

    def view_inputs():
        request.max_content_length = 19 * 1024**2
        if (
            request.args
            or set(request.files) != set(hull.NAMES)
            or any(len(request.files.getlist(name)) != 1 for name in hull.NAMES)
            or set(request.form) - {"resolution", "name", "parent", "canvas"}
            or any(len(request.form.getlist(k)) > 1 for k in request.form)
        ):
            abort(400, "请提供正面、右侧、俯视三张抠图和三视图参数。")
        try:
            resolution = int(request.form.get("resolution", "128"))
        except ValueError:
            abort(400, "请选择三视图分辨率。")
        return {name: request.files[name].stream for name in hull.NAMES}, resolution

    @app.post("/api/views/check")
    def check_views():
        files, resolution = view_inputs()
        try:
            with analyze_lock:
                _, report = hull.prepare(files, resolution, preview=True)
            return jsonify(report)
        except ValueError as exc:
            abort(400, str(exc))

    @app.post("/api/views")
    def create_views():
        def from_views():
            files, resolution = view_inputs()
            title = request.form.get("name", "").strip() or "三视图模型"
            if len(title) > 80 or not title.isprintable():
                abort(400, "请使用 80 字以内的单行名称。")
            parent = request.form.get("parent", "")
            if parent:
                old = get_job(parent)
                if old["options"]["mode"] != "hull" or old["status"] in {"queued", "running"}:
                    abort(400, "请从已结束的三视图任务开始。")
            with analyze_lock:
                return Job(
                    Options(mode="hull", resolution=resolution),
                    files,
                    title,
                    parent,
                    root=runs,
                    layout=layout_param(),
                )

        return enqueue(from_views)

    @app.post("/api/reference/cutout")
    def outline_reference():
        """Return a temporary view for local comparison. No job or cloud submission."""
        request.max_content_length = 19 * 1024**2
        if (
            request.args
            or request.form
            or set(request.files) != {"image"}
            or len(request.files.getlist("image")) != 1
        ):
            abort(400, "请选择一张用于校对的参考图。")
        source = request.files["image"].stream
        if source.seek(0, 2) > 18 * 1024**2:
            abort(413)
        if not reference_slot.acquire(blocking=False):
            abort(429, "本机正在处理另一张校对图，请稍后再试。")
        try:
            source.seek(0)
            original, cut = BytesIO(), BytesIO()
            prepare.save_input(source, original)
            original.seek(0)
            method = prepare.cutout(original, cut)
            cut.seek(0)
            response = send_file(cut, mimetype="image/png")
            response.headers["X-Forma-Mask"] = method
            return response
        except ValueError as exc:
            abort(400, str(exc))
        except (RuntimeError, OSError):
            abort(400, "本机无法自动抠图，请使用带透明背景的 PNG 图片。")
        finally:
            reference_slot.release()

    @app.post("/api/jobs/<key>/repair")
    def preview_repair(key):
        request.max_content_length = 64 * 1024
        job = get_job(key)
        values = request.get_json(silent=True)
        if type(values) is not dict or set(values) - {
            "digest",
            "keep",
            "pose",
            "axis",
            "mm",
            "repair",
        }:
            abort(400, "请指定部件、尺寸和修复参数。")
        try:
            with analyze_lock:
                model = geometry.read_glb(finish.validate_source(job, runs / key))
                _, proof = finish.check_repair(model, geometry.analyze(model), values, preview=True)
                return jsonify(proof)
        except (ValueError, RecursionError) as exc:
            abort(400, str(exc))

    @app.post("/api/jobs/<key>/base")
    def preview_base(key):
        request.max_content_length = 64 * 1024
        job = get_job(key)
        values = request.get_json(silent=True)
        if type(values) is not dict or values.get("base_mm") is None:
            abort(400, "请指定切平深度。")
        try:
            with analyze_lock:
                model = geometry.read_glb(finish.validate_source(job, runs / key))
                settings, model, _ = finish.approve(model, geometry.analyze(model), values)
                return jsonify(finish.checked_base(model, settings))
        except (ValueError, RecursionError) as exc:
            abort(400, str(exc))

    @app.post("/api/jobs/<key>/audit")
    def audit_model(key):
        request.max_content_length = 64 * 1024
        values = request.get_json(silent=True)
        job = get_job(key)
        if not audit_slot.acquire(blocking=False):
            abort(429, "本机正在检查其他模型，请稍后再试。")
        try:
            path = finish.validate_source(job, runs / key)
            return jsonify(audit.check(path, values, BLENDER))
        except ValueError as exc:
            abort(400, str(exc))
        finally:
            audit_slot.release()

    @app.post("/api/jobs/<key>/finish")
    def finish_model(key):
        request.max_content_length = 64 * 1024
        if request.content_length and request.content_length > 64 * 1024:
            abort(400, "修整参数过长。")

        def new_version():
            job = get_job(key)
            values = request.get_json(silent=True)
            with analyze_lock:
                return Job.refine(job, values, root=runs)

        return enqueue(new_version)

    @app.post("/api/jobs/<key>/cancel")
    def cancel_job(key):
        state = get_job(key)
        with queue_lock:
            if key not in pending or state["status"] not in {"queued", "running"}:
                abort(409, "任务已结束或不在当前服务的队列中。")
            job, future = pending[key]
            job.cancel_event.set()
            # Future.cancel may run the completion callback in this same thread.
            if future.cancel():
                job.mark_cancelled()
        return jsonify(get_job(key)), 202

    @app.get("/files/<key>/<name>")
    def file(key, name):
        job = get_job(key)
        if name == recovery.RECEIPT or (runs / key / name).is_symlink():
            abort(404)
        if name == "design.zip":
            try:
                bundle = library.design_archive(runs / key, job)
            except ValueError as exc:
                abort(400, str(exc))
            except OSError:
                abort(500, "生成文件包失败，请检查版本文件和可用空间。")
            return send_file(
                bundle,
                mimetype="application/zip",
                as_attachment=True,
                download_name=f"forma-{key}-design.zip",
            )
        if name == "forma-3d.zip":
            members = ("source.png", "cutout.png", "raw.ply")
            resolution = job["options"].get("resolution")
            if (
                not resolution
                or not set(members).issubset(job["files"])
                or any((runs / key / f).is_symlink() for f in members)
            ):
                abort(404)
            bundle = BytesIO()
            with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED, compresslevel=2) as archive:
                for member in members:
                    archive.write(runs / key / member, member)
                archive.writestr(
                    "manifest.json", json.dumps({"format": "forma-3d-v1", "resolution": resolution})
                )
            if bundle.tell() > 32 * 1024**2:
                abort(413, "网格包超过 32 MiB，请分别下载各文件。")
            bundle.seek(0)
            return send_file(
                bundle,
                mimetype="application/zip",
                as_attachment=True,
                download_name=f"forma-3d-{key}.zip",
            )
        if (
            name not in job["files"]
            and name not in ("job.json", "run.log")
            and not (name == "mask.png" and job.get("mask_ready"))
        ):
            abort(404)
        if name in ("model.3mf", "model.stl"):
            return send_from_directory(
                runs / key,
                name,
                as_attachment=True,
                download_name=f"forma-{key}{Path(name).suffix}",
            )
        return send_from_directory(runs / key, name, as_attachment=bool(request.args.get("save")))

    def trial_request():
        request.max_content_length = 8192
        if request.content_length and request.content_length > 8192:
            abort(400, "试印参数过长。")
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or type(data.get("revision")) is not int:
            abort(400, "请刷新后填写本次试印参数。")
        return data

    @app.route("/api/jobs/<key>/trials", methods=["GET", "POST"])
    def print_trials(key):
        job = get_job(key)
        folder = runs / key
        try:
            if request.method != "POST":
                return jsonify(book=trials.read(folder, job), profiles=slicing.choices())
            data = trial_request()
            if data.keys() != {"revision", "index", "trial"}:
                raise ValueError("请提交实物试印信息。")
            entry = {"kind": "actual", **trials.actual(data["trial"])}
            with trial_lock:
                book = trials.save(
                    folder, job, entry, revision=data["revision"], index=data["index"]
                )
            return jsonify(book=book)
        except library.Conflict as exc:
            abort(409, str(exc))
        except ValueError as exc:
            abort(400, str(exc))
        except OSError:
            abort(500, "本地试印记录读写失败，请检查目录权限和磁盘空间。")

    @app.post("/api/jobs/<key>/slice")
    def slice_model(key):
        job = get_job(key)
        folder = runs / key
        data = trial_request()
        if data.keys() != {"revision", "settings"}:
            abort(400, "请先选择本机试切参数。")
        if not slice_slot.acquire(blocking=False):
            abort(429, "已有离线试切正在运行，请稍后再试。")
        try:
            before = trials.read(folder, job)
            if before["revision"] != data["revision"]:
                raise library.Conflict("其他页面已更新试印记录，请刷新后再试。")
            entry = slicing.run(folder, job["result"], data["settings"])
            with trial_lock:
                fresh = get_job(key)
                if trials.empty(fresh)["digest"] != before["digest"]:
                    raise library.Conflict("试切期间成品发生变化，请刷新任务。")
                book = trials.save(folder, fresh, entry, revision=before["revision"])
            return jsonify(book=book)
        except library.Conflict as exc:
            abort(409, str(exc))
        except ValueError as exc:
            abort(400, str(exc))
        except OSError:
            abort(500, "离线试切失败，请检查安装目录、磁盘空间和权限。")
        finally:
            slice_slot.release()

    @app.post("/api/jobs/<key>/open-bambu")
    def open_bambu(key):
        job = get_job(key)
        path = runs / key / "model.3mf"
        if "model.3mf" not in job["files"] or path.is_symlink() or not path.is_file():
            abort(400, "此任务尚未生成 3MF 文件。")
        executable = printing.studio_path()
        if not executable:
            abort(409, "未发现 Bambu Studio，下载 3MF 后手动导入，或配置 FORMA_BAMBU_STUDIO。")
        if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
            abort(409, "当前没有图形桌面，请下载 3MF 后导入 Bambu Studio。")
        try:
            subprocess.Popen(
                [executable, path.resolve()],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            abort(409, "无法启动 Bambu Studio，请检查配置或下载 3MF。")
        return jsonify(ok=True)

    @app.post("/api/jobs/<key>/open")
    def open_blend(key):
        job = get_job(key)
        path = runs / key / "model.blend"
        if "model.blend" not in job["files"] or path.is_symlink() or not path.is_file():
            abort(400, "模型尚未生成。")
        if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
            abort(409, "当前会话没有图形桌面，请下载 .blend 后打开。")
        subprocess.Popen(
            [BLENDER, "--disable-autoexec", path],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return jsonify(ok=True)

    return app


def serve_local(port: int, *, runs: Path = RUNS, host: str = "127.0.0.1"):
    from waitress import serve

    address = IPv4Address(host)
    local = "127.0.0.1" if address.is_unspecified else str(address)
    print(f"Forma · 造物工坊 http://{local}:{port}   Ctrl+C 停止", flush=True)
    if not address.is_loopback:
        print(
            f"监听 {address}:{port}，其他设备可查看记录、下载文件和提交任务。仅在可信网络使用。",
            flush=True,
        )
    serve(
        create_app(runs, host=str(address)),
        host=str(address),
        port=port,
        threads=4,
        max_request_body_size=34 * 1024**2,
        expose_tracebacks=False,
    )

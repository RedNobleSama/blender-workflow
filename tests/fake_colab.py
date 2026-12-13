"""Loopback-only ComfyUI fixture for H3 image and TripoSR integration tests.

Use `with fake_colab(png_path) as worker` and launch the client subprocess with
`env={**os.environ, **worker.env}`. H3 resolves its paths at import time.
Running this file with a PNG argument prints the environment and waits for Ctrl+C.
"""

import argparse
import hashlib
import json
import re
import secrets
import threading
from contextlib import contextmanager
from copy import deepcopy
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

CHECKPOINTS = ("sd_xl_base_1.0.safetensors", "v1-5-pruned-emaonly.safetensors")
NODES = (
    "CLIPTextEncode",
    "EmptyLatentImage",
    "KSampler",
    "LoadImage",
    "ImageScale",
    "VAEEncode",
    "VAEDecode",
    "SaveImage",
)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200, mime="image/png"):
        binary = isinstance(data, bytes)
        body = data if binary else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime if binary else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authenticated(self, path):
        worker = self.server
        valid = self.headers.get("Authorization") == f"Bearer {worker.token}"
        worker.requests.append({"method": self.command, "path": path, "authenticated": valid})
        if worker.token and not valid:
            self.reply({"error": "Unauthorized"}, 401)
            return False
        return True

    def do_GET(self):
        route = urlsplit(self.path)
        path = route.path
        if not self.authenticated(path):
            return
        server = self.server
        if path == "/system_stats":
            self.reply({"devices": [{"name": "Fake Colab (loopback)", "vram_total": 24 * 2**30}]})
        elif path in (
            "/object_info",
            "/object_info/CheckpointLoaderSimple",
            "/object_info/FormaTripoSR",
        ):
            catalog = {node: {} for node in NODES}
            catalog["CheckpointLoaderSimple"] = {
                "input": {"required": {"ckpt_name": [server.checkpoints]}}
            }
            if server.mesh is not None:
                catalog["FormaTripoSR"] = {
                    "input": {
                        "required": {
                            "filename": ["STRING"],
                            "resolution": ["INT", {"default": 128}],
                        }
                    },
                    "output_node": True,
                }
            if path == "/object_info":
                self.reply(catalog)
            else:
                node = path.split("/")[-1]
                self.reply({node: catalog[node]} if node in catalog else {})
        elif path == "/queue":
            self.reply({"queue_running": [], "queue_pending": []})
        elif path.startswith("/history/"):
            key = path.removeprefix("/history/")
            self.reply({key: server.history[key]} if key in server.history else {})
        elif path == "/view" and parse_qs(route.query).get("filename") == ["fixture.png"]:
            self.reply(server.png)
        elif (
            path == "/view"
            and parse_qs(route.query).get("filename", [None])[0] in server.mesh_files
        ):
            filename = parse_qs(route.query)["filename"][0]
            self.reply(server.mesh_files[filename], mime="application/octet-stream")
        else:
            self.reply({}, 404)

    def upload(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 18 * 1024**2:
            return self.reply({}, 413)
        content_type = self.headers.get("Content-Type", "")
        header = f"Content-Type: {content_type}\r\n\r\n".encode()
        form = BytesParser(policy=policy.default).parsebytes(header + self.rfile.read(length))
        files = [
            part
            for part in form.iter_parts()
            if part.get_param("name", header="Content-Disposition") == "image"
        ]
        if len(files) != 1 or not files[0].get_filename():
            return self.reply({"error": "Expected a PNG image upload"}, 400)
        name = files[0].get_filename()
        self.server.uploads.append({"filename": name, "data": files[0].get_payload(decode=True)})
        self.reply({"name": name, "subfolder": "", "type": "input"})

    def mesh_prompt(self, key, payload, graph):
        worker = self.server
        inputs = graph["forma"]["inputs"]
        name = inputs["filename"]
        res = inputs["resolution"]
        expected = {
            "forma": {"class_type": "FormaTripoSR", "inputs": {"filename": name, "resolution": res}}
        }
        if (
            worker.mesh is None
            or not re.fullmatch(r"forma-[0-9a-f]{32}\.png", name)
            or name not in {u["filename"] for u in worker.uploads}
            or res not in (96, 128, 192, 256)
            or graph != expected
        ):
            return self.reply({"error": "Unexpected Forma graph or input"}, 400)
        extra = payload.get("extra_data", {})
        worker.mesh_prompts.append({"id": key, **inputs, "graph": graph, "extra_data": extra})
        output = name.removesuffix(".png") + ".ply"
        worker.mesh_files[output] = worker.mesh
        mesh = {
            "filename": output,
            "type": "output",
            "subfolder": "",
            "sha256": hashlib.sha256(worker.mesh).hexdigest(),
        }
        entry = {
            "prompt": [0, key, graph, extra, ["forma"]],
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {"forma": {"forma_mesh": [mesh]}},
        }
        if worker.edit_mesh_history:
            entry = deepcopy(entry)
            worker.edit_mesh_history(entry)
        worker.history[key] = entry
        self.reply({"prompt_id": key})

    def do_POST(self):
        if not self.authenticated(self.path):
            return
        if self.path == "/upload/image":
            return self.upload()
        if self.path != "/prompt":
            return self.reply({}, 404)
        try:
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            key = payload.get("prompt_id") or secrets.token_hex(16)
            graph = payload["prompt"]
            if "forma" in graph:
                return self.mesh_prompt(key, payload, graph)
            sampler = graph["isamp"]["inputs"]
            latent = graph["latent"]["inputs"]
            record = {
                "id": key,
                "prompt": graph[sampler["positive"][0]]["inputs"]["text"],
                "negative_prompt": graph[sampler["negative"][0]]["inputs"]["text"],
                "checkpoint": graph["ckpt"]["inputs"]["ckpt_name"],
                "seed": sampler["seed"],
                "steps": sampler["steps"],
                "cfg": sampler["cfg"],
                "width": latent["width"],
                "height": latent["height"],
            }
        except (ValueError, TypeError, KeyError, IndexError):
            return self.reply({"error": "Expected an H3 SD text-to-image graph"}, 400)
        if record["checkpoint"] not in self.server.checkpoints:
            return self.reply({"error": "Unknown checkpoint"}, 400)
        self.server.prompts.append(record)
        image = {"filename": "fixture.png", "subfolder": "", "type": "output"}
        self.server.history[key] = {
            "prompt": [0, key, graph, payload.get("extra_data", {}), ["isave"]],
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": {"isave": {"images": [image]}},
        }
        self.reply({"prompt_id": key})


@contextmanager
def fake_colab(png_path, *, checkpoints=CHECKPOINTS, require_auth=True, mesh_path=None):
    """Yield an isolated endpoint, request records and a client environment override."""
    with (
        TemporaryDirectory(prefix="fake-colab-") as folder,
        ThreadingHTTPServer(("127.0.0.1", 0), Handler) as worker,
    ):
        worker.url = f"http://127.0.0.1:{worker.server_port}"
        worker.png = Path(png_path).read_bytes()
        worker.mesh = Path(mesh_path).read_bytes() if mesh_path is not None else None
        worker.mesh_prompts, worker.uploads, worker.mesh_files = [], [], {}
        worker.edit_mesh_history = None
        worker.checkpoints = list(checkpoints)
        worker.requests, worker.prompts, worker.history = [], [], {}
        worker.token = secrets.token_urlsafe(24) if require_auth else ""
        # Mirror H3's per-URL token storage without importing its global configuration.
        root = Path(folder)
        private = root / "secrets.json"
        key = hashlib.sha256(worker.url.encode()).hexdigest()
        tokens = {key: worker.token} if require_auth else {}
        (root / "config.json").write_text(json.dumps({"colab_url": worker.url}))
        private.write_text(json.dumps({"colab_tokens": tokens}))
        worker.env = {
            "H3_STUDIO_DATA": str(root),
            "H3_STUDIO_SECRETS": str(private),
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        thread = threading.Thread(target=worker.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield worker
        finally:
            worker.shutdown()
            thread.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("png", type=Path)
    parser.add_argument("--mesh", type=Path)
    args = parser.parse_args()
    with fake_colab(args.png, mesh_path=args.mesh) as worker:
        print(json.dumps(worker.env), flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            print(json.dumps({"requests": worker.requests, "prompts": worker.prompts}))

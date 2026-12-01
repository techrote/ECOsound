"""Loopback-only laboratory server. No external service or audio device required."""
from __future__ import annotations
from copy import deepcopy
from dataclasses import asdict
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import random
import threading
import time
import urllib.parse
import webbrowser
from . import ENGINE_VERSION, __version__
from .analysis import analyze, compact_visuals
from .archive import _campaign, build_instrument, diverse_order
from .audio import write_wav
from .dsp import RenderConfig, render
from .evolution import CampaignConfig, crossover, evaluate_genome, mutate, run_campaign
from .genome import active_node_indices, genome_id
from .storage import read_json, write_json


def _integer(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer in [{low}, {high}]")
    return value


class Laboratory:
    def __init__(self, archive: Path, workspace: Path):
        self.archive, self.workspace = Path(archive).resolve(), Path(workspace).resolve()
        if self.archive == self.workspace or self.workspace.is_relative_to(self.archive) or self.archive.is_relative_to(self.workspace):
            raise ValueError("archive and local workspace must be separate directories")
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.base = read_json(self.archive / "index.json") if (self.archive / "index.json").exists() else {
            "schema": "ecosound.archive.v1", "title": "ECOSOUND", "summary": {}, "instruments": []}
        self.instruments = {row["id"]: row for row in self.base["instruments"]}
        self.local = read_json(self.workspace / "index.json") if (self.workspace / "index.json").exists() else {"instruments": []}
        self.instruments.update({row["id"]: row for row in self.local["instruments"]})
        self.lock = threading.RLock()
        self.render_slots = threading.BoundedSemaphore(2)
        self.jobs, self.stops = {}, {}

    def index(self):
        with self.lock:
            result = deepcopy(self.base)
            result["instruments"] = list(self.instruments.values())
            result["summary"]["instrument_count"] = len(self.instruments)
            return result

    def lookup(self, identifier):
        if not isinstance(identifier, str) or identifier not in self.instruments:
            raise KeyError("unknown instrument identifier")
        row = self.instruments[identifier]
        full = self.archive / "instruments" / f"{identifier}.json"
        return read_json(full) if row.get("record_url", "").startswith("/archive/") and full.is_file() else row

    def remember(self, rows):
        with self.lock:
            local = {row["id"]: row for row in self.local["instruments"]}
            for row in rows:
                self.instruments[row["id"]] = row
                local[row["id"]] = row
            self.local["instruments"] = list(local.values())
            write_json(self.workspace / "index.json", self.local)

    def custom_render(self, data):
        instrument = self.lookup(data.get("id"))
        config = RenderConfig(sample_rate=44100, duration=data.get("duration", 2.4), pitch=data.get("pitch", 220),
                              velocity=data.get("velocity", .8), seed=0, oversample=2)
        config.validate()
        if config.duration > 8:
            raise ValueError("interactive render duration is limited to 8 seconds")
        identifier = hashlib.sha256((genome_id(instrument["genome"]) + json.dumps(asdict(config), sort_keys=True)).encode()).hexdigest()[:20]
        result = render(instrument["genome"], config)
        report = analyze(result.samples, config.sample_rate)
        wav = write_wav(self.workspace / "renders" / f"{identifier}.wav", result.samples, config.sample_rate)
        write_json(self.workspace / "renders" / f"{identifier}.json", {"render": result.provenance, "wav": wav, "analysis": report})
        return {"audio_url": f"/local/renders/{identifier}.wav", "metrics": report["metrics"], "descriptors": report["descriptors"],
                "visuals": compact_visuals(result.samples, config.sample_rate, 160), "provenance": result.provenance}

    def offspring(self, data, breeding=False):
        seed = _integer(data.get("seed", 42), "seed", 0, 2**63 - 1)
        count = 1 if breeding else _integer(data.get("count", 4), "count", 1, 8)
        parents = [self.lookup(data.get("a" if breeding else "id"))]
        if breeding:
            parents.append(self.lookup(data.get("b")))
        rng, rows, rejected = random.Random(seed), [], []
        ancestors = {a["id"]: a for parent in parents for a in parent.get("lineage", [])}
        for parent in parents:
            ancestors[parent["candidate_id"]] = {**parent, "id": parent["candidate_id"]}
        for i in range(count):
            child, event = crossover(parents[0]["genome"], parents[1]["genome"], rng) if breeding else mutate(parents[0]["genome"], rng)
            evaluation = evaluate_genome(child, CampaignConfig()).to_dict()
            if not evaluation["viable"]:
                rejected.append({"index": i, "reasons": evaluation["reasons"]})
                continue
            candidate_id = f"interactive-{genome_id(child)[:16]}-{seed}-{i}"
            record = {**evaluation, "id": candidate_id, "genome": child, "event": event,
                      "parents": [p["candidate_id"] for p in parents], "generation": max(p["generation"] for p in parents) + 1,
                      "campaign": "Human-guided breeding" if breeding else "Human-guided mutation"}
            try:
                rows.append(build_instrument(record, self.workspace, ancestors, url_prefix="/local"))
                ancestors[candidate_id] = record
            except ValueError as exc:
                rejected.append({"index": i, "reasons": [str(exc)]})
        self.remember(rows)
        return {"instruments": rows, "rejected": rejected, "seed": seed, "requested": count}

    def start_campaign(self, data):
        budget = _integer(data.get("evaluations", 64), "evaluations", 8, 2000)
        seed = _integer(data.get("seed", 42), "seed", 0, 2**63 - 1)
        with self.lock:
            if any(job["status"] in ("running", "queued", "rendering") for job in self.jobs.values()):
                raise RuntimeError("A campaign is already running; wait or stop it before starting another")
            if len(self.jobs) >= 32:
                raise ValueError("This server session has reached 32 campaigns; restart for another session")
            job_id = f"{time.time_ns():x}"
            config = CampaignConfig(name=f"interactive-{job_id}", evaluations=budget, seed=seed,
                                    mode=data.get("mode", "topology"), target=data.get("target", "any"), workers=1)
            config.validate()
            self.jobs[job_id] = {"job_id": job_id, "status": "queued", "progress": {"completed": 0, "total": budget}}
            stop = self.stops[job_id] = threading.Event()
            threading.Thread(target=self._campaign_job, args=(job_id, config, stop), daemon=True).start()
        return {"job_id": job_id, "status": "queued"}

    def _campaign_job(self, job_id, config, stop):
        directory = self.workspace / "campaigns" / job_id
        def progress(state):
            with self.lock:
                self.jobs[job_id].update(status="running", progress={"completed": state.evaluated, "total": config.evaluations},
                                         summary=state.summary, population=[{"id": row["id"], "descriptors": row["descriptors"],
                                         "quality": row["quality"]} for row in state.archive.values()])
        try:
            state = run_campaign(config, directory, progress_callback=progress, should_stop=stop.is_set)
            if stop.is_set():
                with self.lock:
                    self.jobs[job_id].update(status="stopped", summary=state.summary)
                return
            with self.lock:
                self.jobs[job_id]["status"] = "rendering"
            _, records, ancestors = _campaign(directory)
            selected = [r for r in records if r["generation"] > 0 and len(active_node_indices(r["genome"])) >= 3]
            instruments, failures = [], []
            for row in diverse_order(selected):
                if stop.is_set():
                    break
                try:
                    instruments.append(build_instrument(row, directory / "population", ancestors,
                                       url_prefix=f"/local/campaigns/{job_id}/population"))
                except ValueError as exc:
                    failures.append({"id": row["id"], "reason": str(exc)})
                if len(instruments) >= 12:
                    break
            self.remember(instruments)
            with self.lock:
                self.jobs[job_id].update(status="stopped" if stop.is_set() else "completed", summary=state.summary,
                                         instruments=instruments, audition_rejections=failures)
            write_json(directory / "delivery.json", {"instruments": [r["id"] for r in instruments], "audition_rejections": failures})
        except Exception as exc:
            with self.lock:
                self.jobs[job_id].update(status="failed", error=f"{type(exc).__name__}: {exc}")


def make_server(archive: Path, workspace: Path, port: int = 8765):
    lab, web_root = Laboratory(archive, workspace), Path(__file__).parent / "web"
    class Handler(BaseHTTPRequestHandler):
        server_version = "ECOSOUND/0.1"
        def log_message(self, format, *args):
            pass

        def json_response(self, value, status=200):
            payload = json.dumps(value, allow_nan=False, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
            try:
                if path == "/api/status":
                    with lab.lock:
                        jobs = [{"job_id": key, "status": value["status"]} for key, value in lab.jobs.items()]
                    return self.json_response({"engine_version": ENGINE_VERSION, "version": __version__, "mutable": True, "campaigns": jobs})
                if path.startswith("/api/campaign/"):
                    identifier = path.rsplit("/", 1)[-1]
                    with lab.lock:
                        if identifier not in lab.jobs:
                            return self.json_response({"error": "unknown campaign"}, 404)
                        job = deepcopy(lab.jobs[identifier])
                    return self.json_response(job)
                if path == "/archive/index.json":
                    return self.json_response(lab.index())
                if path.startswith("/archive/"):
                    root, relative = lab.archive, path[len("/archive/"):]
                elif path.startswith("/local/"):
                    root, relative = lab.workspace, path[len("/local/"):]
                elif path in ("/", "/index.html", "/style.css", "/app.js"):
                    root, relative = web_root, "index.html" if path == "/" else path[1:]
                else:
                    return self.json_response({"error": "resource not found"}, 404)
                candidate = (root / relative).resolve()
                if not candidate.is_relative_to(root.resolve()) or not candidate.is_file():
                    return self.json_response({"error": "resource not found"}, 404)
                payload = candidate.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(candidate.name)[0] or "application/octet-stream")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except (OSError, ValueError, KeyError) as exc:
                self.json_response({"error": str(exc)}, 400)

        def do_POST(self):
            origin = self.headers.get("Origin")
            allowed = {f"http://127.0.0.1:{self.server.server_port}", f"http://localhost:{self.server.server_port}"}
            if origin and origin not in allowed:
                return self.json_response({"error": "actions must originate from this local laboratory"}, 403)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 1 <= length <= 65536:
                    return self.json_response({"error": "request body must contain 1..65536 bytes"}, 413)
                data = json.loads(self.rfile.read(length), parse_constant=lambda value: (_ for _ in ()).throw(ValueError("nonfinite JSON number")))
                if not isinstance(data, dict):
                    raise ValueError("request must be a JSON object")
                path = urllib.parse.urlsplit(self.path).path
                if path == "/api/campaign":
                    return self.json_response(lab.start_campaign(data), 202)
                if path.startswith("/api/campaign/") and path.endswith("/stop"):
                    identifier = path.split("/")[3]
                    if identifier not in lab.stops:
                        raise KeyError("unknown campaign")
                    lab.stops[identifier].set()
                    return self.json_response({"status": "stopping", "job_id": identifier})
                if path not in ("/api/render", "/api/mutate", "/api/breed"):
                    return self.json_response({"error": "action not found"}, 404)
                if not lab.render_slots.acquire(blocking=False):
                    return self.json_response({"error": "both render slots are busy; retry when the current action completes"}, 429)
                try:
                    result = lab.custom_render(data) if path == "/api/render" else lab.offspring(data, breeding=path == "/api/breed")
                finally:
                    lab.render_slots.release()
                return self.json_response(result)
            except KeyError as exc:
                self.json_response({"error": str(exc)}, 404)
            except RuntimeError as exc:
                self.json_response({"error": str(exc)}, 409)
            except (ValueError, TypeError, OSError) as exc:
                self.json_response({"error": str(exc)}, 400)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.lab = lab
    return server


def serve(archive: Path, workspace: Path, port: int = 8765, open_browser: bool = True):
    _integer(port, "port", 1, 65535)
    with make_server(archive, workspace, port) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"ECOSOUND {__version__} · {url}\nPress Ctrl+C to stop the local laboratory.", flush=True)
        if open_browser:
            threading.Timer(.3, lambda: webbrowser.open(url)).start()
        try:
            server.serve_forever(poll_interval=.2)
        finally:
            for event in server.lab.stops.values():
                event.set()

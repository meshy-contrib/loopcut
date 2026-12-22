"""Meshy v2 tasks with bounded polling and unauthenticated model downloads."""

import re
import time

from .. import __loopcut_version__
from .http import ByokError, check_url
from .payloads import artifact, data_uri

API_URL = "https://api.meshy.ai/openapi/v2"
USER_AGENT = "loopcut/" + ".".join(map(str, __loopcut_version__))
ENDPOINTS = {"meshy_text_to_3d": "text-to-3d", "meshy_image_to_3d": "image-to-3d", "meshy_remesh": "remesh"}
MODELS = {tool: "remesh" if endpoint == "remesh" else "latest" for tool, endpoint in ENDPOINTS.items()}
TEXTURE_MODEL = "meshy-7"
MAX_POLLS = 120
POLL_INTERVAL = 2.0
FORMATS = {"glb": (b"glTF", "model/gltf-binary"), "fbx": (b"Kaydara FBX Binary", "model/vnd.fbx")}


def execute(tool, inputs, files, client, key, *, sleep=None, max_polls=MAX_POLLS,
            poll_interval=POLL_INTERVAL) -> list[dict]:
    sleep = time.sleep if sleep is None else sleep
    endpoint = ENDPOINTS[tool]
    format = "glb"
    if endpoint == "remesh":
        quad = inputs.get("quad", False)
        format = "fbx" if quad else "glb"
        payload = {"model_url": data_uri(files["model"]), "topology": "quad" if quad else "triangle"}
        if "face_limit" in inputs:
            payload["target_polycount"] = inputs["face_limit"]
    else:
        textured = inputs.get("should_texture", True)
        payload = {"ai_model": MODELS[tool], "should_texture": textured}
        if textured:
            payload["texture_model"] = TEXTURE_MODEL
        if endpoint == "text-to-3d":
            payload["prompt"] = inputs["prompt"]
        else:
            payload["image_url"] = data_uri(files["reference"])
    payload["target_formats"] = [format]
    headers = {"Authorization": f"Bearer {key}", "User-Agent": USER_AGENT}
    task = client.json("POST", f"{API_URL}/{endpoint}", headers=headers, payload=payload)
    task_id = task.get("id")
    if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", task_id):
        raise ByokError("vendor_failed", "Meshy returned an invalid task ID")
    task_url = f"{API_URL}/tasks/{task_id}"
    for attempt in range(max_polls + 1):
        state = task.get("status")
        if state == "SUCCEEDED":
            break
        if state not in ("PENDING", "IN_PROGRESS"):
            raise ByokError("vendor_failed", "Meshy task failed or was canceled")
        if attempt == max_polls:
            raise ByokError("vendor_failed", "Meshy task did not complete before the polling limit")
        sleep(poll_interval)
        task = client.json("GET", task_url, headers=headers)
    output = task.get("output")
    urls = output.get("model_urls") if isinstance(output, dict) else None
    url = urls.get(format) if isinstance(urls, dict) else None
    if not isinstance(url, str) or not url:
        raise ByokError("vendor_failed", f"Meshy returned no {format.upper()} model")
    data = client.download(check_url(url))
    magic, mime = FORMATS[format]
    if not data.startswith(magic):
        raise ByokError("vendor_failed", f"Meshy returned an invalid {format.upper()} model")
    return [artifact("model", mime, data, request_id=task_id)]

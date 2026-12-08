"""Build gusan-chatgpt-plugin.zip, the package uploaded at platform.openai.com/plugins (docs/mcp/submission-pack.md, §2).

    python make_zip.py              (stdlib only)
    python make_zip.py --no-video   early upload before the demo video exists: leaves demo_recording_url out and
                                    writes gusan-chatgpt-plugin-no-video.zip

The ZIP holds plugin.json, mcp.json and assets/logo.png at its root. It is not built while a placeholder such as
<VERIFIED NAME> or <DEMO VIDEO LINK> is still in the files, nor when a documented limit is broken (5 positive and 3
negative test cases, field lengths, the logo, no "free" in the ChatGPT texts).
"""
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = ("plugin.json", "mcp.json", "assets/logo.png")
OUT = HERE / "gusan-chatgpt-plugin.zip"
OUT_NO_VIDEO = HERE / "gusan-chatgpt-plugin-no-video.zip"
VIDEO_PLACEHOLDER = "<DEMO VIDEO LINK>"
PLACEHOLDER = re.compile(r"<[A-Z][A-Z0-9 ._-]*>")
MIB = 1024 * 1024


def png_size(path):
    """(width, height) of a PNG, or None when the file is not one."""
    with open(path, "rb") as f:
        head = f.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", head[16:24])


def problems(no_video=False):
    out = [name + " is missing" for name in FILES if not (HERE / name).is_file()]
    if out:
        return out
    texts = {name: (HERE / name).read_text(encoding="utf-8") for name in ("plugin.json", "mcp.json")}
    for name, text in texts.items():
        for found in sorted(set(PLACEHOLDER.findall(text))):
            if no_video and found == VIDEO_PLACEHOLDER:
                continue
            out.append("%s still has the placeholder %s" % (name, found))
        try:
            json.loads(text)
        except ValueError as e:
            out.append("%s is not valid JSON: %s" % (name, e))
    if out:
        return out

    plugin = json.loads(texts["plugin.json"])
    openai = plugin.get("extensions", {}).get("com.openai", {})
    ui, review = openai.get("interface", {}), openai.get("review", {})
    if re.search(r"\bfree\b", texts["plugin.json"], re.I):
        out.append("plugin.json says \"free\": the plugin guidelines don't allow advertising pricing or trials")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", str(plugin.get("name", ""))):
        out.append("name must be lowercase letters, numbers and single hyphens")
    for key, limit in (("displayName", 30), ("shortDescription", 30), ("longDescription", 4000)):
        if not ui.get(key) or len(ui[key]) > limit:
            out.append("interface.%s is missing or over %d characters" % (key, limit))
    for key in ("developerName", "category", "websiteURL", "supportURL", "privacyPolicyURL", "termsOfServiceURL"):
        if not ui.get(key):
            out.append("interface.%s is missing" % key)
        elif key.endswith("URL") and not str(ui[key]).startswith("https://"):
            out.append("interface.%s must be an https:// address" % key)
    prompts = ui.get("defaultPrompt") or []
    if len(prompts) > 3 or any(len(p) > 128 for p in prompts):
        out.append("defaultPrompt: at most 3 prompts of 128 characters")
    if ui.get("developerName") != plugin.get("author", {}).get("name"):
        out.append("author.name and developerName should both be the verified developer name")

    cases = review.get("test_cases", {})
    positive, negative = cases.get("positive") or [], cases.get("negative") or []
    if len(positive) != 5 or len(negative) != 3:
        out.append("test cases: exactly 5 positive and 3 negative (now %d and %d)" % (len(positive), len(negative)))
    for i, case in enumerate(positive, 1):
        for key in ("description", "prompt", "tools_triggered", "expected_behavior"):
            if not case.get(key):
                out.append("positive case %d has no %s" % (i, key))
    for i, case in enumerate(negative, 1):
        for key in ("description", "prompt"):
            if not case.get(key):
                out.append("negative case %d has no %s" % (i, key))
    if not no_video and not str(review.get("demo_recording_url", "")).startswith("https://"):
        out.append("review.demo_recording_url must be an https:// link to the demo video")

    if ui.get("logo") != "./assets/logo.png":
        out.append("interface.logo should be ./assets/logo.png")
    logo = HERE / "assets" / "logo.png"
    size = png_size(logo)
    if logo.stat().st_size > 5 * MIB:
        out.append("assets/logo.png is over 5 MiB")
    if size is None:
        out.append("assets/logo.png is not a PNG")
    elif size[0] != size[1] or not 48 <= size[0] <= 4096:
        out.append("assets/logo.png must be square, 48 to 4,096 px (it is %dx%d)" % size)

    servers = json.loads(texts["mcp.json"]).get("mcpServers", {})
    if len(servers) != 1:
        out.append("mcp.json must hold exactly one server")
    for name, server in servers.items():
        # The upload check wants extensions.com.openai.auth.type on the server entry. For OAuth with dynamic client
        # registration: type "oauth", client.mode "dcr", and the three endpoint URLs (no client ID or secret).
        auth = server.get("extensions", {}).get("com.openai", {}).get("auth", {})
        if auth.get("type") not in ("none", "oauth", "mixed"):
            out.append("mcp.json server %s needs extensions.com.openai.auth.type (none, oauth or mixed)" % name)
        elif auth["type"] != "none":
            mode = auth.get("client", {}).get("mode")
            keys = ["authorizationUrl", "tokenUrl"] + (["registrationUrl"] if mode == "dcr" else [])
            for key in keys:
                if not str(auth.get(key, "")).startswith("https://"):
                    out.append("mcp.json server %s: auth.%s must be an https:// address" % (name, key))
            if mode not in ("provided", "dcr", "cimd"):
                out.append("mcp.json server %s: auth.client.mode must be provided, dcr or cimd" % name)
            if "clientSecret" in json.dumps(auth):
                out.append("mcp.json server %s: never put a client secret in the package" % name)
    return out


def main():
    no_video = "--no-video" in sys.argv[1:]
    found = problems(no_video)
    if found:
        print("Not built. Fix these first:\n- " + "\n- ".join(found))
        return 1
    out = OUT_NO_VIDEO if no_video else OUT
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name in FILES:
            if no_video and name == "plugin.json":
                plugin = json.loads((HERE / name).read_text(encoding="utf-8"))
                plugin["extensions"]["com.openai"]["review"].pop("demo_recording_url", None)
                z.writestr(name, json.dumps(plugin, indent=2, ensure_ascii=False) + "\n")
            else:
                z.write(HERE / name, arcname=name)
    print("wrote %s (%s bytes): %s" % (out, format(out.stat().st_size, ","), ", ".join(FILES)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

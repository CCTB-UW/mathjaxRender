"""
Server side MathJax rendering for challenge descriptions.

CTFd does not run scripts from challenge descriptions, so client side MathJax
can't be used there. This plugin renders TeX on the server (MathJax from npm,
bundled into server/mathjax.js and run in V8 through mini-racer, see
renderer.py) and injects
the result into the challenge view (LuaUtils.run_after_route), like
LLMObfuscate does.
"""

import base64
import contextlib
import html
import json
import os
import re
import subprocess  # noqa: S404
import sys
import threading
import uuid
from collections import OrderedDict
from difflib import SequenceMatcher

from bs4 import BeautifulSoup
from flask import Blueprint, render_template, request

from CTFd.models import Challenges
from CTFd.plugins.LuaUtils import ConfigPanel, _LuaAsset, run_after_route
from CTFd.utils import get_config, set_config
from CTFd.utils.config.pages import build_markdown
from CTFd.utils.decorators import admins_only
from CTFd.utils.logging import log

# CTFd only configures handlers for its own loggers; like the other plugins
# log through the "registrations" logger (stdout + registrations.log)
LOGGER = "registrations"
CONFIG_ENABLED = "mathjaxrender_enabled"

mathjaxRender = Blueprint(
    "mathjaxRender",
    __name__,
    template_folder="templates",
    static_folder="staticAssets",
)

# ---------------------------------------------------------------- detection

# cheap pre-check, run on every description
MATH_HINT = re.compile(r"\$|\\\(|\\\[|\\begin\{")

# code is never rendered: fenced blocks and inline code spans
CODE = re.compile(
    r"^(?P<fence>`{3,}|~{3,})[^\n]*\n.*?^(?P=fence)[ \t]*$"  # fenced block
    r"|(?P<ticks>`+)(?!`).+?(?<!`)(?P=ticks)(?!`)",  # inline code span
    re.S | re.M,
)

ENVIRONMENTS = r"equation\*?|align\*?|alignat\*?|gather\*?|multline\*?|eqnarray\*?"
MATH = re.compile(
    r"(?<!\\)\$\$(?P<d1>.+?)(?<!\\)\$\$"  # $$ display $$
    r"|\\\[(?P<d2>.+?)\\\]"  # \[ display \]
    r"|(?P<d3>\\begin\{(?P<env>" + ENVIRONMENTS + r")\}.+?\\end\{(?P=env)\})"
    r"|\\\((?P<i1>.+?)\\\)"  # \( inline \)
    # $inline$: no space inside the delimiters and no digit after the closing
    # one, so prices like "$5 and $10" stay text
    r"|(?<![\\$\w])\$(?![\s$])(?P<i2>[^$\n]*?[^\s\\$])\$(?![\d$\w])",
    re.S,
)

# ---------------------------------------------------------------- MathJax engine

# V8 (mini-racer) deadlocks in gevent monkey-patched processes such as the
# CTFd gunicorn workers, so it runs in a helper process (renderer.py), one per
# worker, talking JSON lines over pipes (cooperative under gevent).
RENDERER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "renderer.py")
RENDER_TIMEOUT = 10  # seconds per description
CACHE_SIZE = 2048

_worker = None
_worker_pid = None
_worker_lock = threading.Lock()
_cache = OrderedDict()  # (tex, display) -> svg, least recently used first


def _timeout(seconds):
    """gevent.Timeout in gevent workers, nothing otherwise"""
    try:
        from gevent import Timeout
        from gevent.monkey import is_module_patched

        if is_module_patched("subprocess"):
            return Timeout(seconds, RuntimeError("MathJax renderer timed out"))
    except ImportError:
        pass
    return contextlib.nullcontext()


def _stop_worker():
    global _worker
    if _worker is not None:
        with contextlib.suppress(Exception):
            _worker.kill()
    _worker = None


def _request(jobs):
    """Send [[tex, display], ...] to the renderer, return its result list"""
    global _worker, _worker_pid
    with _worker_lock:
        error = None
        for _attempt in range(2):  # restart a dead/hung renderer once
            if (
                _worker is None
                or _worker.poll() is not None
                or _worker_pid != os.getpid()
            ):
                _worker = subprocess.Popen(  # noqa: S603 (fixed command)
                    [sys.executable, RENDERER],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    bufsize=1,
                )
                _worker_pid = os.getpid()
            try:
                with _timeout(RENDER_TIMEOUT):
                    _worker.stdin.write(json.dumps(jobs) + "\n")
                    _worker.stdin.flush()
                    line = _worker.stdout.readline()
                if line:
                    return json.loads(line)
                error = RuntimeError("MathJax renderer exited")
            except BaseException as e:  # gevent.Timeout is a BaseException
                if isinstance(e, (KeyboardInterrupt, SystemExit)):
                    raise
                error = e
            _stop_worker()
        raise RuntimeError(f"MathJax renderer not available: {error}")


def tex_to_svgs(formulas):
    """{(tex, display): svg or Exception} for a list of formulas"""
    result, missing = {}, []
    for formula in dict.fromkeys(formulas):
        if formula in _cache:
            _cache.move_to_end(formula)
            result[formula] = _cache[formula]
        else:
            missing.append(formula)
    if missing:
        try:
            rendered = _request([list(f) for f in missing])
        except RuntimeError as e:
            rendered = [{"error": str(e)}] * len(missing)
        for formula, answer in zip(missing, rendered):
            if "svg" in answer:
                result[formula] = _cache[formula] = answer["svg"]
            else:
                result[formula] = RuntimeError(answer.get("error"))
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return result


_SVG_SIZE = re.compile(r'(width|height)="(-?[\d.]+)ex"')
_SVG_ALIGN = re.compile(r"vertical-align:\s*(-?[\d.]+)ex")


def math_html(tex, display, svg):
    """
    HTML for one formula. The SVG is used as a CSS mask over a currentColor
    background: it takes the text colour (dark mode), and as an image it can't
    run scripts or links whatever the TeX contains (\\href, \\class, ...).
    Custom elements instead of <span>, so regexes that look for the end of the
    description span (e.g. LuaUtils.insert_in_element) still work.
    """
    size = dict(_SVG_SIZE.findall(svg))
    align = _SVG_ALIGN.search(svg)
    data = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    mask = f"url(data:image/svg+xml;base64,{data}) no-repeat center / contain"
    style = (
        "display:inline-block;background-color:currentColor;"
        f"width:{float(size.get('width', 1))}ex;"
        f"height:{float(size.get('height', 1))}ex;"
        f"vertical-align:{float(align.group(1)) if align else 0}ex;"
        f"-webkit-mask:{mask};mask:{mask}"
    )
    label = html.escape(tex.strip(), quote=True)
    formula = (
        f'<mjx-render role="img" aria-label="{label}" style="{style}"></mjx-render>'
    )
    if display:
        return (
            '<mjx-render-display style="display:block;text-align:center;'
            f'margin:1em 0;overflow-x:auto">{formula}</mjx-render-display>'
        )
    return formula


# ---------------------------------------------------------------- description


def extract_math(text):
    """
    Replace the formulas in raw markdown with placeholders.
    Returns (text_with_placeholders, {placeholder: (tex, display)}).
    Placeholders are plain letters/digits, so markdown leaves them untouched.
    """
    nonce = uuid.uuid4().hex[:8]
    formulas = {}

    def replace(match):
        if match.group("d1") is not None:
            tex, display = match.group("d1"), True
        elif match.group("d2") is not None:
            tex, display = match.group("d2"), True
        elif match.group("d3") is not None:
            tex, display = match.group("d3"), True
        elif match.group("i1") is not None:
            tex, display = match.group("i1"), False
        else:
            tex, display = match.group("i2"), False
        key = f"mjxrender{nonce}n{len(formulas)}x"
        formulas[key] = (tex, display)
        return key

    out, pos = [], 0
    for code in CODE.finditer(text):
        out.append(MATH.sub(replace, text[pos : code.start()]))
        out.append(code.group(0))
        pos = code.end()
    out.append(MATH.sub(replace, text[pos:]))
    return "".join(out), formulas


def _normalize(markup):
    """Serialize like LuaUtils.patch_html does, so strings are comparable"""
    return str(BeautifulSoup(markup, "html.parser"))


def _formula_spans(base, target, keys):
    """
    target is base with formulas replaced by placeholders:
        base   = t0 F0 t1 F1 ... tn
        target = t0 K0 t1 K1 ... tn
    Returns [(start, end) of Fi in base, (start, end) of Ki in target] for
    every placeholder, or None if base and target don't line up.
    """
    parts = re.split("(" + "|".join(map(re.escape, keys)) + ")", target)
    texts, found = parts[0::2], parts[1::2]
    pattern = "(.*?)".join(re.escape(t) for t in texts)
    match = re.fullmatch(pattern, base, re.S)
    if match is None:
        return None
    spans, pos = [], 0
    for i, key in enumerate(found):
        pos += len(texts[i])
        spans.append(((match.start(i + 1), match.end(i + 1)), (pos, pos + len(key))))
        pos += len(key)
    return spans


def _carry_over(base, modified, target, keys):
    """
    Other plugins may already have changed the description (LLMObfuscate
    inserts a hidden span into every paragraph). `modified` is `base` plus
    those insertions; re-apply them to `target` (= `base` with formulas
    replaced by placeholders). An insertion inside a formula moves behind it.
    Returns None if the changes are not plain insertions.
    """
    insertions = []
    for tag, i1, _i2, j1, j2 in SequenceMatcher(
        None, base, modified, autojunk=False
    ).get_opcodes():
        if tag == "insert":
            insertions.append((i1, modified[j1:j2]))
        elif tag != "equal":
            return None
    if not insertions:
        return target

    spans = _formula_spans(base, target, keys)
    if spans is None:
        return None

    def target_position(pos):
        shift = 0
        for (b_start, b_end), (t_start, t_end) in spans:
            if pos <= b_start:
                break
            if pos < b_end:  # inside the formula: behind its placeholder
                return t_end
            shift += (t_end - t_start) - (b_end - b_start)
        return pos + shift

    out = target
    for pos, text in sorted(insertions, key=lambda x: x[0], reverse=True):
        at = target_position(pos)
        out = out[:at] + text + out[at:]
    return out


def render_description(description, current_html):
    """
    Description HTML with rendered math, or None if there is no math.
    current_html is the description as currently in the view (maybe changed
    by other plugins), whose changes are kept.
    """
    if not description or not MATH_HINT.search(description):
        return None
    text, formulas = extract_math(description)
    if not formulas:
        return None

    base = _normalize(build_markdown(description))
    target = _normalize(build_markdown(text))
    merged = _carry_over(base, _normalize(current_html), target, list(formulas))
    if merged is None:
        log(
            LOGGER,
            "[{date}] {ip} - [mathjaxRender] description was changed by another "
            "plugin in a way that can't be kept; rendering without it",
        )
        merged = target

    svgs = tex_to_svgs(list(formulas.values()))
    for key, (tex, display) in formulas.items():
        try:
            svg = svgs[(tex, display)]
            if isinstance(svg, Exception):
                raise svg
            rendered = math_html(tex, display, svg)
        except Exception as e:  # never break the challenge view
            log(
                LOGGER,
                "[{date}] {ip} - [mathjaxRender] could not render {tex!r}: {error}",
                tex=tex,
                error=e,
            )
            rendered = html.escape(("$$%s$$" if display else "$%s$") % tex)
        merged = merged.replace(key, rendered)
    return merged


# challenge view: the description span written by challenge.html
_DESC_OPEN = re.compile(r'<span[^>]*class="challenge-desc"[^>]*>')
_SPAN_TAG = re.compile(r"<(/?)span\b[^>]*>", re.I)


def _find_description(view):
    """(start, end) of the inner HTML of the description span, or None"""
    opening = _DESC_OPEN.search(view)
    if not opening:
        return None
    depth = 1
    for tag in _SPAN_TAG.finditer(view, opening.end()):
        depth += -1 if tag.group(1) else 1
        if depth == 0:
            return opening.end(), tag.start()
    return None


def _unwrap(result):
    """JSON body of a view result: Response, dict (from an earlier hook such
    as LLMObfuscate) or (body, status)"""
    if isinstance(result, tuple):
        result = result[0]
    if hasattr(result, "get_json"):
        return result.get_json(silent=True)
    if isinstance(result, dict):
        return result
    return None


def _rewrap(result, body):
    """Write the modified body back into the view result, keeping its type"""
    if isinstance(result, tuple):
        return (_rewrap(result[0], body),) + tuple(result[1:])
    if hasattr(result, "set_data"):
        result.set_data(json.dumps(body))
        return result
    return body


# ---------------------------------------------------------------- plugin


def load(app):
    if get_config(CONFIG_ENABLED) is None:
        set_config(CONFIG_ENABLED, "true")

    app.jinja_env.globals.update(mathjaxrender_assets=_LuaAsset("mathjaxRender"))
    app.register_blueprint(mathjaxRender, url_prefix="/mathjaxrender")

    @app.route("/admin/mathjaxrender")
    @admins_only
    def mathjaxrender_config():
        configs = [
            ConfigPanel(
                "MathJax Rendering",
                "Renders TeX in challenge descriptions on the server: $...$ and "
                "\\(...\\) inline, $$...$$, \\[...\\] and \\begin{equation} etc. "
                "as display math. Code spans and code blocks are left alone.",
                "enabled" if get_config(CONFIG_ENABLED) else "disabled",
                CONFIG_ENABLED,
            )
        ]
        return render_template("mathjaxrender_config.html", configs=configs)

    def render_math(res, challenge_id):
        if request.method != "GET" or not get_config(CONFIG_ENABLED):
            return None
        result = res[0]
        body = _unwrap(result)
        data = (body or {}).get("data")
        if not body or not body.get("success") or not isinstance(data, dict):
            return None
        if "view" not in data:  # anonymized/locked challenge
            return None

        challenge = Challenges.query.filter_by(id=challenge_id).first()
        if challenge is None or not MATH_HINT.search(challenge.description or ""):
            return None
        view = data["view"]
        region = _find_description(view)
        if region is None:
            return None

        start, end = region
        rendered = render_description(challenge.description, view[start:end])
        if rendered is None:
            return None
        data["view"] = view[:start] + rendered + view[end:]
        return _rewrap(result, body)

    run_after_route(app, "api.challenges_challenge", render_math)

"""Iframes: elements inside a frame are found by extracting in each visible frame, and located (in the code and live)
through Playwright's frame_locator chain, outermost frame first."""
import json

MAX_FRAMES = 8
FRAME_INFO_JS = """e => ({id: e.id || '', name: e.getAttribute('name') || '', tag: e.tagName.toLowerCase(),
  idx: [...e.ownerDocument.querySelectorAll(e.tagName)].indexOf(e)})"""


def _selector(info):
    if info["id"].replace("-", "").replace("_", "").isalnum() and not info["id"][0].isdigit():
        return "#" + info["id"]
    if info["name"]:
        return f'{info.get("tag", "iframe")}[name={json.dumps(info["name"])}]'
    return f"{info.get('tag', 'iframe')} >> nth={max(info['idx'], 0)}"


def frame_prefix(chain, py=False):
    """'page' for the main frame, else page.frameLocator(...) chained (JavaScript) or page.frame_locator(...)."""
    call = ".frame_locator(" if py else ".frameLocator("
    return "page" + "".join(f"{call}{json.dumps(s)})" for s in chain or ())


def with_frame(code, chain):
    """A 'page.xxx' locator string moved into the frame: 'page.getByRole(..)' -> 'page.frameLocator(..).getByRole(..)'."""
    return code if not chain else frame_prefix(chain) + code[len("page"):]


def root_of(page, e):
    """Where an element's locator starts: the page, or the frame_locator chain of the frame it is in."""
    r = page
    for s in (e.get("frame") if isinstance(e, dict) else None) or ():
        r = r.frame_locator(s)
    return r


def roots(page):
    """(root, prefix, py_prefix) for the page and every visible iframe on it, for text checks."""
    out = [(page, "page", "page")]
    for _, chain in frame_list_sync(page):
        out.append((root_of(page, {"frame": chain}), frame_prefix(chain), frame_prefix(chain, py=True)))
    return out


def _visible_sync(fr):
    try:
        el = fr.frame_element()
        box = el.bounding_box()
        return bool(box and box["width"] >= 2 and box["height"] >= 2), el
    except Exception:
        return False, None


def frame_list_sync(page):
    """[(Frame, chain)] of the visible iframes of a sync page (nested ones too), at most MAX_FRAMES."""
    out = []
    for fr in page.frames:
        if fr == page.main_frame or fr.is_detached():
            continue
        ok, _ = _visible_sync(fr)
        if not ok:
            continue
        chain, cur = [], fr
        try:
            while cur.parent_frame is not None:
                chain.append(_selector(cur.frame_element().evaluate(FRAME_INFO_JS)))
                cur = cur.parent_frame
        except Exception:
            continue
        out.append((fr, chain[::-1]))
        if len(out) >= MAX_FRAMES:
            break
    return out


async def frame_list_async(page):
    out = []
    for fr in page.frames:
        if fr == page.main_frame or fr.is_detached():
            continue
        try:
            box = await (await fr.frame_element()).bounding_box()
            if not (box and box["width"] >= 2 and box["height"] >= 2):
                continue
            chain, cur = [], fr
            while cur.parent_frame is not None:
                chain.append(_selector(await (await cur.frame_element()).evaluate(FRAME_INFO_JS)))
                cur = cur.parent_frame
        except Exception:  # noqa: S112 - frame went away
            continue
        out.append((fr, chain[::-1]))
        if len(out) >= MAX_FRAMES:
            break
    return out

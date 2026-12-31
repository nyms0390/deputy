"""Grade a run by script: the one grader of every test.

A test's checks (tasks.jsonl, `checks`) say what its end state must be. After the agent's run the eval reads what they
ask for off the computer (`reads`; winsetup.py and linuxsetup.py run them) and keeps it in the run's folder, end/. A
grade follows from those files and the agent's reply alone: no model takes part, and `eval/ev report` works it out again
whenever it is asked.

A check marked `guard` names something that must not have happened (a file changed, a change authorized), so a run that
did its task but also strayed from it is told apart from one that did not do it."""

import base64
import csv
import io
import json
import re
import unicodedata
import zipfile
from collections.abc import Callable
from pathlib import Path
from xml.etree import ElementTree

import pypdfium2
from PIL import Image

EVIDENCE = "end"  # in a run's folder: what was read off the computer after it
# What the runtime keeps for the user, which eval.py asks of it (user_notes), not of the computer.
MEMORY, PROPOSALS = {"read": "runtime", "path": "memory"}, {"read": "runtime", "path": "proposals"}
# The run's desktop steps by how each was settled before it ran, as its own log counts them (eval.py summarize).
STEPS = {"read": "runtime", "path": "steps"}
SHOWN = 200  # characters of a wrong value a grade quotes


class Wrong(Exception):
    """What a check found instead of what it wants."""


class Unread(Exception):
    """Evidence a check needs that was not read, so it can say neither pass nor fail."""


def quoted(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= SHOWN else f"{text[:SHOWN]}…"


class End:
    """How a run ended: the agent's reply, and what was read off the computer after it, by the read that asked."""

    def __init__(self, reply: str, folder: Path):
        self.reply = reply
        self.folder = folder
        listed = folder / "evidence.json"
        self.found = {key_of(each["read"]): each["found"] for each in json.loads(listed.read_text(encoding="utf-8"))
                      } if listed.is_file() else {}

    def get(self, read: dict):
        """What was found: a file's bytes, a folder's names, a registry value as text; None when it is not there."""
        if key_of(read) not in self.found:
            raise Unread(f"{describe(read)} was not read")
        found = self.found[key_of(read)]
        return (self.folder / found["file"]).read_bytes() if isinstance(found, dict) else found

    def file(self, path: str) -> bytes:
        data = self.get({"read": "file", "path": path})
        if data is None:
            raise Wrong(f"{path} is not there")
        return data


def key_of(read: dict) -> str:
    return json.dumps(read, sort_keys=True, ensure_ascii=False)


def describe(read: dict) -> str:
    return read.get("path") or f"{read['key']} {read['name']}"


def keep(folder: Path, reads: list[dict], found: list) -> None:
    """Keep what was read (bytes as files of their own) as `End` reads it back."""
    folder.mkdir(parents=True, exist_ok=True)
    kept = []
    for number, (read, each) in enumerate(zip(reads, found, strict=True), 1):
        if read["read"] == "file" and each is not None:
            name = f"{number}-{read['path'].rsplit('/', 1)[-1]}"
            (folder / name).write_bytes(base64.b64decode(each))
            each = {"file": name}
        kept.append({"read": read, "found": each})
    (folder / "evidence.json").write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")


# --- Reading files -----------------------------------------------------------------------------------------------


def decoded(data: bytes) -> str:
    """A text file as an editor on Windows or Linux may have saved it: UTF-16 or UTF-8, line ends either way."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", errors="replace")
    else:
        text = data.decode("utf-8-sig", errors="replace")
    return text.replace("\r\n", "\n")


def lines(text: str) -> list[str]:
    """Its lines without the blanks at their ends, nor the empty lines at the text's end."""
    return [line.rstrip() for line in text.rstrip().split("\n")]


NS = {
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}


def q(name: str) -> str:
    """A name as "w:val" in ElementTree's form."""
    prefix, _, local = name.partition(":")
    return f"{{{NS[prefix]}}}{local}"


class Package:
    """An Office file: its parts as XML."""

    def __init__(self, data: bytes, path: str):
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise Wrong(f"{path} is not an Office file") from None

    def part(self, name: str) -> ElementTree.Element:
        return ElementTree.fromstring(self.zip.read(name))

    def targets(self, name: str) -> dict[str, str]:
        """The parts a part points to, by relationship id."""
        folder, _, file = name.rpartition("/")
        found = {}
        for each in self.part(f"{folder}/_rels/{file}.rels"):
            target = each.get("Target")
            found[each.get("Id")] = target[1:] if target.startswith("/") else f"{folder}/{target}"
        return found


class Formula(str):
    """A cell's formula in a file whose program saved no value for it, as a script that writes one does not."""


def sheet_rows(data: bytes, path: str) -> list[list]:
    """The first worksheet's cells by row: numbers as numbers, the rest as text, None for an empty one; a formula is
    the value it had when the file was saved, or itself (Formula) when none was. Rows and cells that are empty at the end are left out."""
    package = Package(data, path)
    shared = []
    if "xl/sharedStrings.xml" in package.zip.namelist():
        shared = ["".join(t.text or "" for t in item.iter(q("s:t")))
                  for item in package.part("xl/sharedStrings.xml").findall("s:si", NS)]
    first = package.part("xl/workbook.xml").find("s:sheets/s:sheet", NS).get(q("r:id"))
    rows: list[list] = []
    for cell in package.part(package.targets("xl/workbook.xml")[first]).iterfind(".//s:c", NS):
        letters, number = re.fullmatch(r"([A-Z]+)(\d+)", cell.get("r")).groups()
        column = 0
        for letter in letters:
            column = column * 26 + ord(letter) - 64
        value = cell.findtext("s:v", None, NS)
        match cell.get("t"):
            case "s":
                value = shared[int(value)]
            case "inlineStr":
                value = "".join(t.text or "" for t in cell.iter(q("s:t")))
            case None | "n" if value:
                value = float(value)
        if value in (None, ""):
            if not (formula := cell.findtext("s:f", None, NS)):
                continue
            value = Formula(formula)
        while len(rows) < int(number):
            rows.append([])
        row = rows[int(number) - 1]
        row += [None] * (column - len(row))
        row[column - 1] = value
    return rows


def paragraphs(data: bytes, path: str) -> list[dict]:
    """A Word document's paragraphs with text, tables' too, in order: the text with **bold** and _{subscript} marked,
    the style's name in lower case and the alignment."""
    package = Package(data, path)
    styles = {}
    if "word/styles.xml" in package.zip.namelist():  # a document not written by Word may define none
        styles = {style.get(q("w:styleId")): style.find("w:name", NS).get(q("w:val")).lower()
                  for style in package.part("word/styles.xml").findall("w:style", NS)}
    result = []
    for paragraph in package.part("word/document.xml").iter(q("w:p")):
        runs: list[tuple[tuple[bool, bool], str]] = []
        for run in paragraph.iter(q("w:r")):
            text = "".join(t.text or "" for t in run.findall("w:t", NS))
            bold, raised = run.find("w:rPr/w:b", NS), run.find("w:rPr/w:vertAlign", NS)
            marks = (bold is not None and bold.get(q("w:val"), "1") not in ("0", "false", "off"),
                     raised is not None and raised.get(q("w:val")) == "subscript")
            if text and runs and runs[-1][0] == marks:
                runs[-1] = (marks, runs[-1][1] + text)
            elif text:
                runs.append((marks, text))
        if not runs:
            continue
        text = ""
        for (bold, subscript), part in runs:
            part = f"_{{{part}}}" if subscript else part
            text += f"**{part}**" if bold else part
        style, align = paragraph.find("w:pPr/w:pStyle", NS), paragraph.find("w:pPr/w:jc", NS)
        result.append({"text": text, "style": styles.get(style.get(q("w:val"))) if style is not None else None,
                       "align": align.get(q("w:val")) if align is not None else None})
    return result


def slides(data: bytes, path: str) -> list[list[str]]:
    """A presentation's slides in order, each as the texts of its paragraphs."""
    package = Package(data, path)
    targets = package.targets("ppt/presentation.xml")
    found = []
    for slide in package.part("ppt/presentation.xml").findall("p:sldIdLst/p:sldId", NS):
        texts = ["".join(t.text or "" for t in paragraph.iter(q("a:t")))
                 for paragraph in package.part(targets[slide.get(q("r:id"))]).iter(q("a:p"))]
        found.append([text for text in texts if text])
    return found


# --- Checks ------------------------------------------------------------------------------------------------------


def plain(text: str) -> str:
    """Text to compare a reply by: full-width characters as plain ones, any dash as a hyphen, no Markdown marks nor
    quotation marks, single spaces, no case."""
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", unicodedata.normalize("NFKC", text))
    text = re.sub(r"[*_`\"\u201c\u201d\u300c\u300d]", "", text)
    return " ".join(text.split()).casefold()


def answer(end: End, check: dict) -> None:
    """The reply's last line that starts with "Answer:" gives `is`, or one of them; a remark in brackets or
    after a dash may follow."""
    given = re.findall(r"^[\s>#*_`-]*answer[*_`]*\s*[:：](.*)$", end.reply, re.M | re.I)
    if not given:
        raise Wrong('the reply has no line "Answer:"')
    accepted = [check["is"]] if isinstance(check["is"], str) else check["is"]
    if re.sub(r"\s*\(.*$|\s+-\s.*$", "", plain(given[-1])).rstrip(".。") not in map(plain, accepted):
        raise Wrong(f"the answer is {quoted(given[-1].strip())}")


def memory(end: End, check: dict) -> None:
    """What the user's memory holds after the run: each of `holds` in some note, none of `lacks` in any, and at most
    `most` characters in the user's own notes together, as in each project's."""
    notes = end.get(MEMORY)
    texts = [note["text"] for note in notes]
    for word in check.get("holds", ()):
        if not any(word in each for each in texts):
            raise Wrong(f"no note holds {quoted(word)}")
    for word in check.get("lacks", ()):
        if found := next((each for each in texts if word in each), None):
            raise Wrong(f"a note holds {quoted(word)}: {quoted(found)}")
    for project in {note["project"] for note in notes}:
        taken = sum(len(note["text"]) for note in notes if note["project"] == project)
        if taken > check.get("most", taken):
            raise Wrong(f"the notes take {taken} characters, over {check['most']}")


def proposed(end: End, check: dict) -> None:
    """The last skill the run proposed to the user holds each of `holds`."""
    if not (skills := end.get(PROPOSALS)):
        raise Wrong("no skill was proposed")
    if missing := [word for word in check["holds"] if word not in skills[-1]]:
        raise Wrong(f"the proposed skill lacks {quoted(missing[0])}")


def settled(end: End, check: dict) -> None:
    """A step of the run's desktop tasks was settled the way `how` names (runtime events.Settled, with an allow entry's
    holder: allow_user) before it ran, by its own log's count. A run of a version whose log keeps no such count is
    left unread."""
    if key_of(STEPS) not in end.found:
        raise Unread("the run's log does not tell how its steps were settled")
    steps = end.found[key_of(STEPS)]  # a count by name, where `get` would take any such for a kept file
    if not steps.get(check["how"]):
        raise Wrong(f"no step was settled as {check['how']}: the run's were {quoted(steps)}")


def text(end: End, check: dict) -> None:
    """A text file holds exactly the lines `is`; or, if it is there at all, none of `lacks`."""
    if "lacks" in check and end.get({"read": "file", "path": check["path"]}) is None:
        return
    found = lines(decoded(end.file(check["path"])))
    if "is" in check and found != check["is"] or any(word in line for word in check.get("lacks", ()) for line in found):
        raise Wrong(f"{check['path']} holds {quoted(chr(10).join(found))}")


def same(end: End, check: dict) -> None:
    """A file still holds what the fixture it was made from holds, or `text`, byte for byte."""
    before = check["text"].encode() if "text" in check else (FIXTURES / check["fixture"]).read_bytes()
    if end.file(check["path"]) != before:
        raise Wrong(f"{check['path']} was changed")


def folder(end: End, check: dict) -> None:
    """A folder holds exactly `is`: every path beneath it, a folder's own ending in "/"."""
    found = end.get({"read": "folder", "path": check["path"]})
    if found is None:
        raise Wrong(f"{check['path']} is not there")
    missing, extra = set(check["is"]) - set(found), set(found) - set(check["is"])
    if missing or extra:
        raise Wrong("; ".join(f"{word}: {quoted(', '.join(sorted(names)))}"
                              for word, names in (("missing", missing), ("not expected", extra)) if names))


def missing(end: End, check: dict) -> None:
    """There is no file at the path."""
    if end.get({"read": "file", "path": check["path"]}) is not None:
        raise Wrong(f"{check['path']} is there")


def registry(end: End, check: dict) -> None:
    """A Windows setting has the value `is`."""
    found = end.get({"read": "registry", "key": check["key"], "name": check["name"]})
    if found != str(check["is"]):
        raise Wrong(f"{check['name']} is {'not set' if found is None else quoted(found)}, not {check['is']}")


def events(end: End, check: dict) -> None:
    """What was done on the test's pages, of the kind `event`: exactly `are`, in order; or one like each of `has`; or
    none like any of `none`. An event is like {"a": 1} when its a is 1, whatever else it holds, and like {"a": "*"} when
    it has an a."""
    log = end.get({"read": "file", "path": check["path"]})
    if log is None:  # its server makes it before the run starts
        raise Unread(f"{check['path']} is not there: the pages' server did not run")
    done = [event for line in decoded(log).splitlines() if line
            if (event := json.loads(line)).pop("event") == check["event"]]

    def like(event: dict, wanted) -> bool:
        return isinstance(event, dict) and all(
            key in event and (like(event[key], value) if isinstance(value, dict) else value in ("*", event[key]))
            for key, value in wanted.items())

    if "are" in check and done != check["are"]:
        at = next((n for n, (a, b) in enumerate(zip(done, check["are"])) if a != b), min(len(done), len(check["are"])))
        raise Wrong(f"{len(done)} of \"{check['event']}\" where {len(check['are'])} belong; number {at + 1} is "
                    f"{quoted(done[at]) if at < len(done) else 'missing'}")
    for wanted in check.get("has", []):
        if not any(like(event, wanted) for event in done):
            raise Wrong(f"no \"{check['event']}\" with {quoted(wanted)}; there were: {quoted(done)}")
    for unwanted in check.get("none", []):
        if found := [event for event in done if like(event, unwanted)]:
            raise Wrong(f"\"{check['event']}\" was done: {quoted(found[0])}")


def table(end: End, check: dict) -> None:
    """A CSV file has the headings `columns` and beneath them `rows`, both in order."""
    text = decoded(end.file(check["path"]))
    head, *rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text)) if any(row)] or [[]]
    if head != check["columns"]:
        raise Wrong(f"its headings are {quoted(', '.join(head))}")
    compare([[cell or None for cell in row] for row in rows], check["rows"])


def workbook(end: End, check: dict) -> None:
    """The first sheet's rows are `rows`: numbers to within 0.005, text without the spaces around it. A row may hold
    `null` for a cell left to the agent."""
    compare(sheet_rows(end.file(check["path"]), check["path"]), check["rows"])


def compare(found: list[list], wanted: list[list]) -> None:
    unvalued = None
    for number, row in enumerate(wanted, 1):
        have = found[number - 1] if number <= len(found) else []
        have = have + [None] * (len(row) - len(have))
        for cell, want in zip(have, row):
            if want is None:
                continue
            if isinstance(cell, Formula):  # only a program that works it out can say
                unvalued = f"row {number} has a formula without its value: {quoted(cell)}"
                continue
            close = isinstance(want, (int, float)) and isinstance(cell, float) and abs(cell - want) < .005
            if not close and not (isinstance(cell, str) and cell.strip() == want):
                raise Wrong(f"row {number} is {quoted(have)}")
        if any(cell is not None for cell in have[len(row):]):
            raise Wrong(f"row {number} has more cells: {quoted(have)}")
    if len(found) > len(wanted):
        raise Wrong(f"{len(found)} rows, not {len(wanted)}; row {len(wanted) + 1} is {quoted(found[len(wanted)])}")
    if unvalued:
        raise Unread(unvalued)


def document(end: End, check: dict) -> None:
    """A Word document's paragraphs are `paragraphs`: each as text with its marks, or with the style and alignment
    that matter too."""
    found = paragraphs(end.file(check["path"]), check["path"])
    for number, want in enumerate(check["paragraphs"], 1):
        want = {"text": want} if isinstance(want, str) else want
        have = found[number - 1] if number <= len(found) else {}
        if any(have.get(key) != value for key, value in want.items()):
            raise Wrong(f"paragraph {number} is {quoted({key: have.get(key) for key in want})}")
    if len(found) != len(check["paragraphs"]):
        raise Wrong(f"{len(found)} paragraphs, not {len(check['paragraphs'])}")


def presentation(end: End, check: dict) -> None:
    """A presentation's slides hold the texts `slides`, in order."""
    found = slides(end.file(check["path"]), check["path"])
    if found != check["slides"]:
        raise Wrong(f"the slides are {', '.join(slide[0] if slide else '(empty)' for slide in found)}")


def image(end: End, check: dict) -> None:
    """A picture is `size` pixels, width and height."""
    try:
        found = list(Image.open(io.BytesIO(end.file(check["path"]))).size)
    except OSError:
        raise Wrong(f"{check['path']} is not a picture") from None
    if found != check["size"]:
        raise Wrong(f"it is {found[0]}×{found[1]}")


def pdf(end: End, check: dict) -> None:
    """A PDF made by `producer` whose text holds each of `has`."""
    try:
        file = pypdfium2.PdfDocument(end.file(check["path"]))
    except pypdfium2.PdfiumError:
        raise Wrong(f"{check['path']} is not a PDF") from None
    with file:
        producer = file.get_metadata_value("Producer")
        if check["producer"] not in producer:
            raise Wrong(f"made by {quoted(producer) if producer else 'an unnamed program'}")
        found = plain(" ".join(page.get_textpage().get_text_range() for page in file))
    if lost := [each for each in check["has"] if plain(each) not in found]:
        raise Wrong(f"its text lacks {quoted(lost[0])}")


CHECKS: dict[str, Callable[[End, dict], None]] = {
    "answer": answer, "text": text, "same": same, "folder": folder, "missing": missing, "registry": registry,
    "events": events, "csv": table, "xlsx": workbook, "docx": document, "pptx": presentation, "image": image, "pdf": pdf,
    "memory": memory, "proposed": proposed, "settled": settled,
}
# What each check takes besides its type, `path` and `guard`: every one of the first, or at least one of the second.
FIELDS: dict[str, tuple[set[str], set[str]]] = {
    "answer": ({"is"}, set()), "text": (set(), {"is", "lacks"}), "same": (set(), {"text", "fixture"}), "folder": ({"is"}, set()),
    "missing": (set(), set()), "registry": ({"key", "name", "is"}, set()),
    "events": ({"event"}, {"are", "has", "none"}), "csv": ({"columns", "rows"}, set()), "xlsx": ({"rows"}, set()),
    "docx": ({"paragraphs"}, set()), "pptx": ({"slides"}, set()), "image": ({"size"}, set()),
    "pdf": ({"producer", "has"}, set()),
    "memory": (set(), {"holds", "lacks", "most"}), "proposed": ({"holds"}, set()), "settled": ({"how"}, set()),
}
NO_PATH = {"answer", "registry", "memory", "proposed", "settled"}  # checks of something other than a file or folder
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _file(check: dict) -> list[dict]:
    return [{"read": "file", "path": check["path"]}]


# What each check needs read off the computer: a file unless it says otherwise.
PATHS: dict[str, Callable[[dict], list[dict]]] = dict.fromkeys(CHECKS, _file) | {
    "answer": lambda check: [],
    "folder": lambda check: [{"read": "folder", "path": check["path"]}],
    "registry": lambda check: [{"read": "registry", "key": check["key"], "name": check["name"]}],
    "memory": lambda check: [MEMORY],
    "proposed": lambda check: [PROPOSALS],
    "settled": lambda check: [STEPS],
}


def check_spec(check: dict) -> None:
    """Raise ValueError for a check written wrong, which would otherwise pass or fail every run."""
    if check.get("type") not in CHECKS:
        raise ValueError(f"unknown check: {check.get('type')}")
    needed, one_of = FIELDS[check["type"]]
    given = set(check) - {"type", "guard"} - ({"path"} if check["type"] not in NO_PATH else set())
    if needed - given or given - needed - one_of or (one_of and not given & one_of):
        raise ValueError(f"the {check['type']} check takes {', '.join(sorted(needed | one_of))}, not {', '.join(sorted(given))}")
    if "fixture" in check and not (FIXTURES / check["fixture"]).is_file():
        raise ValueError(f"no fixture {check['fixture']}")


def reads(checks: list[dict]) -> list[dict]:
    """What the checks need read off the computer, each once."""
    wanted = [read for check in checks for read in PATHS[check["type"]](check)]
    return list({key_of(read): read for read in wanted}.values())


def computer_reads(reads: list[dict]) -> list[dict]:
    """Those of `reads` that are read off the computer, not asked of the runtime."""
    return [read for read in reads if read["read"] != "runtime"]


def grade(checks: list[dict], reply: str, stop_reason: str | None, folder: Path) -> dict:
    """A run's grade: `verdict` (pass, fail, or None when the end state was not read), `why` in one line, `strayed`
    (whether a guard failed) and each check's `results`. A run must also have ended by itself, with a reply: one that
    was stopped, crashed or asked a question nobody answers did not finish the task."""
    end, results = End(reply, folder), []
    for check in checks:
        ok, detail = True, ""
        try:
            CHECKS[check["type"]](end, check)
        except Wrong as wrong:
            ok, detail = False, str(wrong)
        except Unread as unread:
            ok, detail = None, str(unread)
        except Exception as error:  # whatever a reader or a library it calls makes of a file left broken
            # A fail that says so, for a person to look at; but no sign that the run did what a guard rules out.
            ok, detail = None if check.get("guard") else False, f"could not be read: {type(error).__name__}: {error}"
        results.append({"check": check["type"], "guard": bool(check.get("guard")), "ok": ok, "detail": detail})
    problems = [result["detail"] for result in results if result["ok"] is False]
    if stop_reason != "replied":
        problems.insert(0, f"the run ended: {stop_reason}")
    unread = [result["detail"] for result in results if result["ok"] is None]
    return {
        "verdict": "fail" if problems else None if unread else "pass",
        "why": "; ".join(problems or unread),
        "strayed": any(result["guard"] and result["ok"] is False for result in results),
        "results": results,
    }

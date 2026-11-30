"""Save immutable drawing photographs, source settings and signed plate orders."""

import json
from pathlib import Path
from threading import RLock
from uuid import uuid4

from image_lab.validation import Conflict, Invalid, identifier, integer, object_value, text, timestamp

from . import hatch, plates


class Cards:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()

    def folder(self, key):
        folder = self.root / identifier(key)
        if not (folder / "card.json").is_file():
            raise Invalid("没有找到这份排线卡")
        return folder

    def read(self, key, revision=None):
        with self.lock:
            folder = self.folder(key)
            card = json.loads((folder / "card.json").read_text())
            if "reading" not in card:
                # Cards saved before the reading was cached get it filled once,
                # so first-article checks always read the stored current row.
                card["reading"] = hatch.report(hatch.pixels(folder / "capture.png"), card["settings"])["reading"]
                self.commit(folder, card)
            if revision is not None and integer(revision, "工作版本", 1) != card["revision"]:
                raise Conflict("排线卡已经改动，请重新打开")
            return card

    @staticmethod
    def commit(folder, card):
        stage = folder / (uuid4().hex + ".tmp")
        stage.write_text(json.dumps(card, ensure_ascii=False, allow_nan=False))
        stage.replace(folder / "card.json")

    def list(self):
        with self.lock:
            rows = []
            for path in self.root.glob("*/card.json"):
                card = json.loads(path.read_text())
                rows.append({**{key: card[key] for key in ("id", "name", "synthetic", "revision")},
                             "plated": bool(card.get("plate")),
                             "reading": card.get("reading"),
                             "modified_ns": path.stat().st_mtime_ns})
            return sorted(rows, key=lambda row: (-row["modified_ns"], row["id"]))

    def create(self, name, title, size, data, config, synthetic=False):
        name = text(name, "排线卡名称", 80, False)
        title = text(title, "原片名称", 140, False)
        with self.lock:
            if len(self.list()) >= 150:
                raise Invalid("排线卡库已达150份")
            key = uuid4().hex
            folder = self.root / key
            folder.mkdir()
            (folder / "capture.png").write_bytes(data)
            card = {"id": key, "revision": 1, "name": name, "photo_name": title, "synthetic": synthetic,
                    "width": size[0], "height": size[1], "settings": config}
            card["reading"] = hatch.report(hatch.pixels(folder / "capture.png"), config)["reading"]
            self.commit(folder, card)
            return card

    def demo(self):
        size, image, config = hatch.practice()
        return self.create("练习 · 双区铅笔稿", "合成排线.png", size, image, config, synthetic=True)

    def update(self, key, value):
        with self.lock:
            card = self.read(key, integer(value.get("revision"), "工作版本", 1))
            incoming = object_value(value.get("settings", {}), "排线设置")
            config = hatch.settings({**card["settings"], **incoming}, (card["width"], card["height"]))
            if card.get("plate") and config != card["settings"]:
                raise Invalid("这张原卡已签压版单，测量框与截线须锁定")
            card.update(name=text(value.get("name", card["name"]), "排线卡名称", 80, False),
                        settings=config, revision=card["revision"] + 1)
            card["reading"] = hatch.report(hatch.pixels(self.photo(key)), config)["reading"]
            self.commit(self.folder(key), card)
            return card

    def photo(self, key):
        return self.folder(key) / "capture.png"

    def measure(self, card):
        return hatch.report(hatch.pixels(self.photo(card["id"])), card["settings"])

    def plate_state(self, key, revision=None):
        """The live evaluation, the signed order and its latest first-article check."""
        card = self.read(key, revision)
        evaluation = (card["plate"]["evaluation"] if card.get("plate")
                      else plates.evaluate(self.measure(card)))
        return card, evaluation, self.first_article_state(card)

    def first_article_state(self, card):
        order = card.get("plate")
        record = order.get("first_article") if order else None
        if not record:
            return None
        missing = {**record, "return_name": "", "return_revision": None, "return_reading": None,
                   "stale": True, "stale_reason": "回卡已经不在卡库中，须重新确认"}
        if not record.get("return_card"):
            return {**missing, "stale": False, "stale_reason": ""}
        try:
            returned = self.read(record["return_card"])
        except Invalid:
            return missing
        # A strip-change record carries no revision of its own; it stays
        # pending until a fresh confirmation stores one.
        changed = record.get("return_revision") is not None and returned["revision"] != record["return_revision"]
        return {**record, "return_name": returned["name"], "return_revision": returned["revision"],
                "return_reading": returned.get("reading"),
                "stale": changed, "stale_reason": "回卡已改动，须重新确认" if changed else ""}

    def open_plate(self, key, body):
        with self.lock:
            body = object_value(body, "压版单")
            card = self.read(key, integer(body.get("revision"), "工作版本", 1))
            if card.get("plate"):
                raise Invalid("这张原卡已经开过压版单，换批请另开一张")
            evaluation = plates.evaluate(self.measure(card))
            if evaluation["blocked"]:
                raise Invalid(plates.label(evaluation))
            card["plate"] = plates.sign(evaluation, card["revision"])
            card["revision"] += 1
            self.commit(self.folder(key), card)
            return card

    def confirm_first_article(self, key, body):
        with self.lock:
            body = object_value(body, "首件确认")
            card = self.read(key, integer(body.get("revision"), "工作版本", 1))
            order = card.get("plate")
            if not order:
                raise Invalid("这张原卡还没有签压版单")
            return_key = identifier(body.get("return_card"))
            if return_key == card["id"]:
                raise Invalid("原稿卡本身不能充当回件")
            returned = self.read(return_key)
            # Only the return card's own stored current-row reading is consulted.
            reading = returned.get("reading")
            record = {"return_card": return_key, "return_name": returned["name"],
                      "return_revision": returned["revision"], "observed": None, "reading": reading,
                      "confirmed_at": timestamp()}
            if not reading:
                record.update(status="pending", message="回卡当前行没有主要笔向读数，待核")
            else:
                record["observed"] = reading["direction"]
                distance = plates.axis_distance(reading["direction"], order["main"])
                if distance <= plates.FIRST_ARTICLE_TOLERANCE:
                    record.update(status="passed", message=f"首件通过 · 与主纹轴向差 {distance:g}°")
                else:
                    record.update(status="returned", message=f"主纹轴向超差 {distance:g}°，退回")
            order.setdefault("attempts", []).append(record)
            order["first_article"] = record
            card["revision"] += 1
            self.commit(self.folder(key), card)
            return card

    def strip_changed(self, key, body):
        """A new edge strip voids the last check until it is confirmed again."""
        with self.lock:
            body = object_value(body, "换边条")
            card = self.read(key, integer(body.get("revision"), "工作版本", 1))
            order = card.get("plate")
            if not order:
                raise Invalid("这张原卡还没有签压版单")
            previous = order.get("first_article") or {}
            record = {"return_card": previous.get("return_card"), "return_name": previous.get("return_name", ""),
                      "return_revision": None, "observed": None, "reading": None,
                      "status": "pending", "message": "已换边条，待重新确认", "confirmed_at": timestamp()}
            order.setdefault("attempts", []).append(record)
            order["first_article"] = record
            card["revision"] += 1
            self.commit(self.folder(key), card)
            return card

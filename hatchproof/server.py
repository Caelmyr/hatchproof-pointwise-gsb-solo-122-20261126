"""Serve stroke direction evidence, plate orders and photographic preparation."""

from io import BytesIO
import os
from pathlib import Path

from flask import Blueprint, jsonify, render_template, request, send_file, url_for

from image_lab import create_app as preparation_app
from image_lab.validation import Invalid, integer, object_value

from . import exports, hatch, plates
from .store import Cards


def download(data, mime, filename):
    return send_file(BytesIO(data), mimetype=mime, max_age=0, download_name=filename, as_attachment=True)


def create_app(directory=None):
    root = Path(directory or os.environ.get("HATCHPROOF_DATA", ".hatchproof-data")).resolve()
    desk = preparation_app(root / "prepare")
    cards = Cards(root / "cards")
    api = Blueprint("hatchproof", __name__, url_prefix="/hatchproof")

    @desk.get("/")
    def home():
        return render_template("hatchproof.html")

    @api.get("/health")
    def health():
        return jsonify(status="ok", app="hatchproof")

    @api.get("/cards")
    def listing():
        return jsonify(cards=cards.list())

    @api.post("/cards")
    def create():
        request.max_content_length = 20 * 1024 * 1024
        upload = request.files.get("photo")
        if not upload or not upload.filename:
            raise Invalid("请选择排线原照")
        size, image = hatch.decode(upload.stream.read(hatch.MAX_IMAGE_BYTES + 1))
        return jsonify(cards.create(request.form.get("name", ""), Path(upload.filename).name[:140],
                                    size, image, hatch.defaults(size))), 201

    @api.post("/practice")
    def practice():
        return jsonify(cards.demo()), 201

    @api.route("/cards/<key>", methods=["GET", "PATCH"])
    def card(key):
        return jsonify(cards.update(key, object_value(request.get_json(silent=True), "排线卡设置"))
                       if request.method == "PATCH" else cards.read(key))

    @api.get("/cards/<key>/capture.png")
    def capture(key):
        return send_file(cards.photo(key), mimetype="image/png", conditional=True)

    def measurement(key):
        card = cards.read(key, request.args.get("revision"))
        image = hatch.pixels(cards.photo(key))
        return card, image, hatch.report(image, card["settings"])

    @api.get("/cards/<key>/measurement")
    def measurement_json(key):
        card, _, result = measurement(key)
        return jsonify(revision=card["revision"], **result)

    @api.get("/cards/<key>/probe")
    def probe(key):
        card = cards.read(key, request.args.get("revision"))
        x = integer(request.args.get("x"), "X", 0, card["width"] - 1)
        y = integer(request.args.get("y"), "Y", 0, card["height"] - 1)
        return jsonify(hatch.point(hatch.pixels(cards.photo(key)), x, y, card["settings"]))

    @api.get("/cards/<key>/plate")
    def plate(key):
        card, evaluation, first_article = cards.plate_state(key, request.args.get("revision"))
        return jsonify(card=card, evaluation=evaluation, first_article=first_article,
                       plates=plates.PLATES, label=plates.label(evaluation))

    @api.post("/cards/<key>/plate")
    def sign_plate(key):
        return jsonify(cards.open_plate(key, object_value(request.get_json(silent=True), "压版单"))), 201

    @api.post("/cards/<key>/plate/first-article")
    def first_article(key):
        return jsonify(cards.confirm_first_article(
            key, object_value(request.get_json(silent=True), "首件确认"))), 201

    @api.post("/cards/<key>/plate/strip")
    def strip(key):
        return jsonify(cards.strip_changed(key, object_value(request.get_json(silent=True), "换边条"))), 201

    @api.get("/cards/<key>/export/plate.png")
    def plate_sheet(key):
        card, image, result = measurement(key)
        evaluation = (card["plate"]["evaluation"] if card.get("plate")
                      else plates.evaluate(result))
        return download(exports.plate_sheet(card, image, result, evaluation), "image/png", "plate-order.png")

    @api.get("/cards/<key>/export/profile.csv")
    def profile(key):
        _, _, result = measurement(key)
        return download(exports.trace_table(result), "text/csv", "hatch-profile.csv")

    @api.get("/cards/<key>/export/proof.png")
    def proof(key):
        card, image, result = measurement(key)
        return download(exports.proof(image, card, result), "image/png", "hatch-proof.png")

    @api.get("/cards/<key>/export/observation.zip")
    def bundle(key):
        card, image, result = measurement(key)
        extra = None
        if card.get("plate"):
            extra = {"plate": exports.plate_sheet(card, image, result, card["plate"]["evaluation"]),
                     "first_article": cards.first_article_state(card)}
        package = exports.package(card, cards.photo(key).read_bytes(), image, result, extra)
        return download(package, "application/zip", f"hatchproof-r{card['revision']}.zip")

    @api.post("/cards/<key>/prepare")
    def prepare(key):
        card = cards.read(key, request.args.get("revision"))
        image = hatch.pixels(cards.photo(key)).astype("float32") / 255
        services = desk.extensions
        asset = services["assets"].put(image, card["photo_name"])
        project = services["store"].create(f'{card["name"]} · 原片准备')
        services["frames"].add(project["id"], project["revision"], [asset["id"]])
        return jsonify(url=url_for("index", project=project["id"])), 201

    desk.register_blueprint(api)
    return desk

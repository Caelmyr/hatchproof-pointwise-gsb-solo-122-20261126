"""Export source readings and the signed plate order."""

from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZipFile
import csv
import json

from PIL import Image, ImageDraw

from . import plates
from .photo import png


def trace_table(result):
    target = StringIO()
    writer = csv.writer(target)
    writer.writerow(("x_px","y_px","red","green","blue","luma","gradient","direction_deg"))
    for p in result["profile"]:
        gradient = "" if p["strength"] is None else f'{p["strength"]:.3f}'
        direction = "" if p["direction"] is None else f'{p["direction"]:.3f}'
        writer.writerow((p["x"],p["y"],*p["rgb"],f'{p["brightness"]:.3f}',gradient,direction))
    return target.getvalue().encode()


def proof(image, card, result):
    height, width = image.shape[:2]
    order = card.get("plate")
    footer = 82 if order else 64
    output = Image.new("RGB",(max(430,width),height+footer),"#333044")
    output.paste(Image.fromarray(image),(0,0))
    draw=ImageDraw.Draw(output)
    c=card["settings"]
    draw.rectangle((c["left"],c["top"],c["right"],c["bottom"]),outline="#a691b8",width=2)
    if result["profile"]:
        draw.line((c["left"],c["focus"],c["right"],c["focus"]),fill="#bb9a84",width=1)
    for p in result["profile"]:
        if p["direction"] is not None:
            draw.point((p["x"],p["y"]),fill="#694a93")
    read=result["reading"]
    detail=(f'Source row {c["focus"]}: main direction {read["direction"]} deg / {read["dominant"]} supported points'
            if read else "This row has no supported orientation")
    draw.text((14,height+13),detail,fill="#f3eee8")
    draw.text((14,height+35),f'Region direction evidence: {result["qualified"]} source points',fill="#e2cbeb")
    if order:
        draw.text((14,height+57),f'Plate {order["plate"]} · main {order["main"]}° · '
                                 f'aux {order["auxiliary"]}° · intersection {order["angle"]}° · '
                                 f'{order["double_points"]}/{order["qualified"]} double-struck',
                  fill="#c6a5d8")
    return png(output)


def plate_sheet(card, image, result, evaluation):
    """Draw both candidate plates, their covered bins and the chosen order."""
    height, width = image.shape[:2]
    top = height + 20
    output = Image.new("RGB", (max(640, width), top + 250), "#2f2b3d")
    output.paste(Image.fromarray(image), (0, 0))
    draw = ImageDraw.Draw(output)
    settings = card["settings"]
    draw.rectangle((settings["left"], settings["top"], settings["right"], settings["bottom"]),
                   outline="#a691b8", width=2)
    count = max(1, max(row["count"] for row in result["histogram"]))
    base, span = top + 170, 130
    chosen = next((row for row in evaluation["candidates"] if row["selected"]), None)
    for index, bin_row in enumerate(result["histogram"]):
        left = 34 + index * (width - 68) / len(result["histogram"])
        right = left + (width - 68) / len(result["histogram"]) - 1
        covered = chosen and (plates.axis_distance(bin_row["direction"], chosen["main"]) <= evaluation["bin_tolerance"]
                              or plates.axis_distance(bin_row["direction"], chosen["auxiliary"]) <= evaluation["bin_tolerance"])
        draw.rectangle((left, base - span * bin_row["count"] / count, right, base),
                       fill="#c79a5b" if covered else "#5f4b78")
    for plate in evaluation["candidates"]:
        for axis, color in ((plate["main"], "#f0c375"), (plate["auxiliary"], "#8ecfe0")):
            for x in (axis, axis + 180):
                if x <= 175:
                    draw.line((34 + (width - 68) * x / 180, top + 8, 34 + (width - 68) * x / 180, base),
                              fill=color, width=2 if plate["selected"] else 1)
    for x, label in ((0, "0°"), (45, "45°"), (90, "90°"), (135, "135°"), (175, "175°")):
        draw.text((34 + (width - 68) * x / 180, base + 4), label, fill="#d9cfe4")
    if chosen:
        draw.text((14, top), f'Plate {chosen["plate"]} · main {chosen["main"]}° · '
                             f'aux {chosen["auxiliary"]}° · intersection {chosen["angle"]}° · '
                             f'covered bins in amber',
                  fill="#f3eee8")
    else:
        draw.text((14, top), "No plate within the 10% double-struck limit", fill="#f3eee8")
    rows = "   ".join(
        f'{row["plate"]}: {row["double_points"]}/{row["qualified"]} = {row["ratio"]:.2%}'
        f'{" ✓" if row["selected"] else ""}' for row in evaluation["candidates"])
    draw.text((14, top + 149), rows, fill="#e2cbeb")
    return png(output)


def package(card, original, image, result, extra=None):
    memory=BytesIO()
    with ZipFile(memory,"w",ZIP_DEFLATED) as stream:
        stream.writestr("drawing.png",original)
        stream.writestr("reading.json",json.dumps({"card":card,"reading":result["reading"],"histogram":result["histogram"]},
                                                  ensure_ascii=False,indent=2))
        stream.writestr("hatch-profile.csv",trace_table(result))
        stream.writestr("hatch-proof.png",proof(image,card,result))
        if extra:
            for name, data in extra.items():
                stream.writestr(f"{name}.png" if name == "plate" else f"{name}.json",
                                data if name == "plate" else json.dumps(data, ensure_ascii=False, indent=2))
    return memory.getvalue()

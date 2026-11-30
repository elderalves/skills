"""Generate numbered annotated screenshots and context crops from sealed audit evidence."""

import argparse
from pathlib import Path
import sys

import audit


COLORS = {"fix": "#b42318", "improvement": "#986000", "good": "#067647", "idea": "#6941c6"}


def render(root):
    from PIL import Image, ImageDraw, ImageFont

    root = Path(root)
    record = audit.load(root)
    findings = {f["id"]: f for f in record["report"]["findings"]}
    output = root / "derived"
    output.mkdir(exist_ok=True)
    artifacts = {}
    for step in record["report"]["steps"]:
        media = step.get("image")
        if not media:
            continue
        original = audit.relative_file(root, media["file"])
        image = Image.open(original).convert("RGB")
        width, height = image.size
        draw = ImageDraw.Draw(image)
        radius = max(13, min(width, height) // 35)
        font = ImageFont.load_default(size=radius)
        crops = []
        for number, marker in enumerate(media.get("markers", []), 1):
            fid = marker.get("finding_id")
            finding = findings.get(fid, {})
            color = COLORS.get(finding.get("category"), "#344054")
            x, y = marker["x"] * width / 100, marker["y"] * height / 100
            bounds = marker.get("bounds")
            if bounds:
                box = (round(bounds["x"] * width / 100), round(bounds["y"] * height / 100),
                       round((bounds["x"] + bounds["width"]) * width / 100),
                       round((bounds["y"] + bounds["height"]) * height / 100))
                draw.rounded_rectangle(box, radius=4, outline=color, width=max(3, width // 400))
                # Keep the numbered badge beside the target so its label remains readable.
                x = box[2] + radius + 6
                if x + radius >= width:
                    x = box[0] - radius - 6
                y = box[1] + radius
            else:
                box = (round(x - radius * 2), round(y - radius * 2),
                       round(x + radius * 2), round(y + radius * 2))
            x, y = max(radius + 1, min(width - radius - 1, x)), max(radius + 1, min(height - radius - 1, y))
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color, outline="white", width=2)
            draw.text((x, y), str(number), fill="white", font=font, anchor="mm")
            pad = max(35, min(width, height) // 12)
            crop_box = (max(0, box[0] - pad), max(0, box[1] - pad),
                        min(width, box[2] + pad), min(height, box[3] + pad))
            crops.append((fid, number, crop_box))
        annotated = output / f"{step['id']}-annotated.png"
        image.save(annotated)
        details = []
        for fid, number, box in crops:
            crop = output / f"{step['id']}-{number:02d}-detail.png"
            image.crop(box).save(crop)
            details.append({"finding_id": fid, "marker": number,
                            "file": crop.relative_to(root).as_posix()})
        artifacts[step["id"]] = {"original": media["file"],
                                  "annotated": annotated.relative_to(root).as_posix(), "details": details}
    audit.write(root / "evidence.json", artifacts)
    return artifacts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    try:
        result = render(args.run)
        print(f"Rendered {len(result)} screenshots; see {args.run / 'evidence.json'}")
    except ImportError:
        print("error: install Pillow using scripts/requirements.txt", file=sys.stderr)
        return 2
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

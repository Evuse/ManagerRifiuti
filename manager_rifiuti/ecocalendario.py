"""Read the flat COVEVAR print layout using its header strips and icon colours."""
import calendar

import cv2
import numpy as np

# RGB fills. MC, CC and the grey factory are commercial services.
FILLS = {
    "O": (151, 110, 66), "TS": (55, 37, 83), "V": (70, 111, 175),
    "P": (178, 223, 236), "C": (249, 171, 43),
    "S": (131, 193, 62),
}


def metal_ink(image, layout):
    """Sample the M swatch in the sixth legend box on a full COVEVAR sheet."""
    rects, row = layout
    left, top, _, _ = rects[0]
    x = round(left + 11.4 * row)
    y = round(top + 33.94 * row)
    radius = round(.36 * row)
    if y + radius >= image.shape[0] or x + radius >= image.shape[1]:
        return None
    patch = image[y-radius:y+radius, x-radius:x+radius]
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (84, 95, 120), (109, 255, 255))
    if cv2.countNonZero(mask) < .15 * mask.size:
        return None
    return np.median(hsv[mask > 0], axis=0)


def has_domestic_metal(cell, ink):
    """M is a single saturated cyan hexagon. MC follows V, P follows O."""
    hsv = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (87, 118, 166), (105, 255, 255))
    if ink is not None:
        hue, sat, value = map(int, ink)
        matched = cv2.inRange(hsv, (hue-5, max(95, sat-55), value-35),
                              (min(109, hue+5), 255, 255))
        mask = cv2.bitwise_or(mask, matched)
    height = cell.shape[0]
    ys, xs = np.nonzero(mask)
    if len(xs) < .055 * height ** 2:
        return False
    # The first icon sits slightly farther right on seven-column pages.
    # Check its span so thin coloured outlines cannot trigger a reading.
    return (np.median(xs) < .99 * height and np.ptp(xs) >= .31 * height
            and np.ptp(ys) >= .32 * height)


def printed_symbols(cell: np.ndarray, ink=None) -> set[str]:
    """The input is one row, starting after the weekday and ending at the gutter."""
    rgb = cv2.cvtColor(cell, cv2.COLOR_BGR2RGB)
    # Require a patch of solid colour, not just lettering or a red outline.
    masks = {}
    for code, fill in FILLS.items():
        color = np.array(fill, dtype=int)
        mask = cv2.inRange(rgb, tuple(map(int, color - 29)), tuple(map(int, color + 29)))
        if cv2.countNonZero(mask) >= 0.065 * cell.shape[0] ** 2:
            masks[code] = mask
    tokens = set(masks)
    if tokens <= {"P", "V"} and has_domestic_metal(cell, ink):
        return {"M"}
    # Light pixels around V/MC lettering can match the cyan fill. A P must
    # occupy a separate hexagon immediately to the right of a brown O.
    if "P" in tokens:
        tokens.remove("P")
        if tokens == {"O"}:
            offset = np.median(np.nonzero(masks["P"])[1]) - np.median(np.nonzero(masks["O"])[1])
            if .40 * cell.shape[0] <= offset <= 1.15 * cell.shape[0]:
                tokens.add("P")
    # The domestic grey I sits BETWEEN brown O and purple TS. The grey
    # factory follows TS and must never be treated as I or as pale blue P.
    if "TS" in tokens and "O" in tokens:
        left = int(np.median(np.nonzero(masks["O"])[1]))
        right = int(np.median(np.nonzero(masks["TS"])[1]))
        if right > left:
            grey = cv2.inRange(rgb[:, left:right], (89, 92, 89), (147, 151, 147))
            if cv2.countNonZero(grey) > cell.shape[0] ** 2 * 0.065:
                tokens.add("I")
    return tokens


def print_layout(image: np.ndarray):
    """Match only the level six/seven-strip layout, leaving angled photos to OCR."""
    h, w = image.shape[:2]
    green = cv2.inRange(image, (28, 149, 75), (110, 217, 158))
    rects = sorted(
        (int(x), int(y), int(width), int(height))
        for x, y, width, height, area in cv2.connectedComponentsWithStats(green)[2][1:]
        if w * .09 < width < w * .18 and 3.6 < width / height < 5.4
        and area > width * height * .48
    )
    if len(rects) not in (6, 7):
        return None
    pitch = (rects[-1][0] - rects[0][0]) / (len(rects) - 1)
    # The same printed width holds six months or six plus next January.
    row = pitch * len(rects) * 27.2 / 825
    if any(abs(x - rects[0][0] - i * pitch) > .09 * pitch
           or abs(y - rects[0][1]) > .12 * row or abs(height - row) > .15 * row
           or abs(width - .92 * pitch) > .05 * pitch or y + 32.2 * row > h
           for i, (x, y, width, height) in enumerate(rects)):
        return None
    return rects, row


def read_months(image, rects, read_lines, names):
    # The optional seventh column is the following January.
    headers = [image[y:y+h, x:x+w] for x, y, w, h in rects[:6]]
    labels = read_lines(headers)
    known = {}
    for index, label in enumerate(labels):
        text = "".join(c for c in label.lower() if c.isalpha())
        if text in names:
            known[index] = names[text]
    starts = {month - i for i, month in known.items()}
    if len(known) < 3 or len(starts) != 1 or not starts <= {1, 7}:
        raise ValueError("Mesi non leggibili o fuori ordine. Controlla le intestazioni verdi.")
    start = starts.pop()
    return [known.get(i, start + i) for i in range(6)]


def read_print(image, layout, year, months, read_lines):
    rects, row = layout
    legend_ink = metal_ink(image, layout)
    crops, rows = [], []
    for month, (x, y, width, _) in zip(months, rects):
        for slot in range(1, calendar.monthrange(year, month)[1] + 1):
            center = y + (slot + .64) * row
            top = round(center - .36 * row)
            label = image[top:round(center + .40 * row), x:round(x + .76 * row)]
            digits = np.where(label.max(axis=2) < 156, 0, 255).astype(np.uint8)
            # Locate the actual baseline, including on the pink holiday rows.
            ink = np.nonzero(digits == 0)[0]
            if len(ink):
                center = top + (float(ink.min()) + float(ink.max())) / 2
            pad = max(1, round(.10 * row))
            digits = cv2.copyMakeBorder(digits, 1, 1, pad, pad, cv2.BORDER_CONSTANT, value=255)
            crops.append(cv2.cvtColor(digits, cv2.COLOR_GRAY2BGR))
            rows.append((month, slot, center, x, width))
    labels = read_lines(crops)
    if len(labels) != len(rows):
        raise ValueError("Lettura dei giorni incompleta. Controlla il foglio.")
    # Use the printed day when it agrees with the sequence. Recover isolated
    # OCR misses only in columns with anchors throughout the entire month.
    anchors = {month: set() for month in months}
    for (month, slot, *_), text in zip(rows, labels):
        if text.strip().lstrip("0") == str(slot):
            anchors[month].add(slot)
    for month, days in anchors.items():
        if len(days) < 10 or min(days) > 9 or max(days) < 22:
            raise ValueError(f"Giorni non leggibili nel mese {month}. Controlla la qualità del foglio.")
    for (month, slot, center, x, width), text in zip(rows, labels):
        day = int(text) if slot in anchors[month] else slot
        cell = image[round(center - .47 * row):round(center + .47 * row),
                     round(x + .30 * width):x + width]
        yield month, day, printed_symbols(cell, legend_ink), slot in anchors[month]

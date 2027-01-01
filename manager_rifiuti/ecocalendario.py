"""Read the flat COVEVAR print layout using its header strips and icon colours."""
import calendar

import cv2
import numpy as np

# RGB fills. MC, CC and the grey factory are commercial services.
FILLS = {
    "O": (151, 110, 66), "TS": (55, 37, 83), "V": (70, 111, 175),
    "M": (19, 165, 216), "P": (178, 223, 236), "C": (249, 171, 43),
    "S": (131, 193, 62),
}


def printed_symbols(cell: np.ndarray) -> set[str]:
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


def read_print(image, layout, year, first_month):
    rects, row = layout
    # The seventh strip belongs to the next year.
    for month, (x, y, width, _) in enumerate(rects[:6], first_month):
        for day in range(1, calendar.monthrange(year, month)[1] + 1):
            center = y + (day + .64) * row
            cell = image[round(center - .47 * row):round(center + .47 * row),
                         round(x + .30 * width):x + width]
            yield month, day, printed_symbols(cell)

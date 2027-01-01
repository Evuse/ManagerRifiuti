from datetime import date

import cv2
import numpy as np

from manager_rifiuti.recognizer import (
    CalendarRecognizer,
    _classify_icon,
    _combine_cell_tokens,
    _complete_semester_hits,
    _fit_label_edges,
    extract_waste_tokens,
    rectify,
)


def test_rectify_does_not_rotate_an_upright_portrait_photo():
    image = np.full((300, 180, 3), 255, dtype=np.uint8)
    corrected = rectify(image)
    assert corrected.shape == image.shape


def test_rectify_keeps_landscape_image():
    image = np.full((180, 300, 3), 255, dtype=np.uint8)
    corrected = rectify(image)
    assert corrected.shape == image.shape


def test_extract_waste_tokens_recognizes_ts_variants():
    assert extract_waste_tokens("TS") == {"TS"}
    assert extract_waste_tokens("T S") == {"TS"}
    assert extract_waste_tokens("T-5") == {"TS"}
    assert extract_waste_tokens("TS O") == {"TS", "O"}
    assert extract_waste_tokens("OITSVMPCS") == {
        "O",
        "I",
        "TS",
        "V",
        "M",
        "P",
        "C",
        "S",
    }
    assert extract_waste_tokens("CC VMC") == {"V"}


def test_recognizer_reads_each_calendar_cell_and_keeps_all_codes(tmp_path, monkeypatch):
    image_path = tmp_path / "calendar.png"
    cv2.imwrite(str(image_path), np.full((620, 1200, 3), 255, dtype=np.uint8))
    recognizer = CalendarRecognizer.__new__(CalendarRecognizer)
    calls = []

    def box(center_x, center_y, width=80, height=12):
        return [
            [center_x - width / 2, center_y - height / 2],
            [center_x + width / 2, center_y - height / 2],
            [center_x + width / 2, center_y + height / 2],
            [center_x - width / 2, center_y + height / 2],
        ]

    def fake_text(image):
        calls.append(image.shape)
        names = ["luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]
        words = [(name, box(column * 200 + 100, 0)) for column, name in enumerate(names)]
        words.append(("O I T S V M S C", box(100, 19)))
        words.append(("O P", box(300, 19)))
        return words

    monkeypatch.setattr(recognizer, "_text", fake_text)

    result = recognizer.recognize(image_path, fallback_year=2026)

    assert len(calls) == 1
    assert {(item.day, item.waste) for item in result.collections} == {
        (date(2026, 7, 1), code) for code in ("O", "I", "TS", "V", "M", "C", "S")
    } | {(date(2026, 8, 1), code) for code in ("O", "P")}


def test_visual_icon_colours_distinguish_requested_and_commercial_types():
    assert _classify_icon(19, 82, 92) == "O"
    assert _classify_icon(18, 148, 155) == "C"
    assert _classify_icon(37, 137, 128) == "S"
    assert _classify_icon(100, 49, 136) == "P"
    assert _classify_icon(105, 97, 112) == "V"
    assert _classify_icon(100, 101, 138) == "M"
    assert _classify_icon(20, 70, 163) is None  # CC
    assert _classify_icon(97, 89, 96) is None  # MC


def test_missing_first_semester_header_is_reconstructed_from_neighbours():
    hits = [(8, 610.0, 138.0), (9, 1150.0, 142.0), (10, 1600.0, 148.0), (11, 2100.0, 152.0)]

    completed = _complete_semester_hits(hits, 3024)

    assert [month for month, _x, _y in completed] == [7, 8, 9, 10, 11, 12]
    assert completed[0][1] == 70.0


def test_split_day_and_weekday_boxes_define_the_icon_margin():
    def box(left, top, right, bottom):
        return [[left, top], [right, top], [right, bottom], [left, bottom]]

    words = []
    for day in range(1, 7):
        y = 100 + day * 50
        words.extend(
            [
                (str(day), box(410, y - 10, 440, y + 10)),
                ("LU", box(455, y - 10, 495, y + 10)),
            ]
        )

    label_start, label_edge = _fit_label_edges(words, 380, 880, 50, 1000)

    assert abs(label_start[0] - 410) < 1
    assert abs(label_edge[0] - 495) < 1


def test_plastic_requires_an_organico_pair():
    assert _combine_cell_tokens("P", set()) == set()
    assert _combine_cell_tokens("P", {"P"}) == set()
    assert _combine_cell_tokens("P", {"O", "P"}) == {"O", "P"}
    assert _combine_cell_tokens("V P", None) == {"V"}


def test_ocr_cannot_add_plastic_to_domestic_waste():
    assert _combine_cell_tokens("P", {"O", "TS"}) == {"O", "TS"}
    assert _combine_cell_tokens("P", {"O", "I", "TS", "P"}) == {"O", "I", "TS"}
    assert _combine_cell_tokens("P", {"O", "C"}) == {"O", "C"}


def test_trailing_january_is_not_part_of_second_semester():
    hits = [(m, i * 120, 10) for i, m in enumerate([7, 8, 9, 10, 11, 12, 1])]
    assert [m for m, _, _ in _complete_semester_hits(hits, 963)] == list(range(7, 13))


def test_printed_calendar_ignores_commercial_symbols_and_next_january(tmp_path):
    colors = {
        "O": "976e42", "I": "767b77", "TS": "35244e", "factory": "767b77",
        "P": "b1deeb", "C": "f7ac29", "CC": "ffe2a0", "V": "4872ad", "MC": "187ca0",
    }
    reader = CalendarRecognizer.__new__(CalendarRecognizer)
    reader._text = lambda image: []
    for n, rows in [
        (6, [(1, 4, "O TS factory"), (1, 7, "O P"), (1, 11, "O I TS factory"),
             (1, 5, "V MC"), (1, 2, "CC"), (4, 29, "O P CC")]),
        (7, [(12, 23, "O P CC"), (12, 30, "O C CC"), (13, 3, "O TS factory")]),
    ]:
        import calendar

        from manager_rifiuti.recognizer import MONTHS

        def labels(crops, first=1 if n == 6 else 7):
            if len(crops) == 1:
                return ["2027"]
            if len(crops) == 6:
                return list(MONTHS)[first-1:first+5]
            return [str(d) for m in range(first, first+6)
                    for d in range(1, calendar.monthrange(2027, m)[1]+1)]
        reader._read_lines = labels
        page = np.full((1296, 963, 3), 255, np.uint8)
        starts = [round(75 + i * 825 / n) for i in range(n)]
        for x in starts:
            page[221:248, x:x + round(760 / n)] = (64, 183, 114)
        expected = set()
        for month, day, icons in rows:
            x = starts[month - (1 if n == 6 else 7)]
            y = round(265.5 + 27.2 * (day - 1))
            for j, code in enumerate(icons.split()):
                point = (x + 51 + 19 * j, y)
                cv2.circle(page, point, 9, tuple(bytes.fromhex(colors[code])[::-1]), -1)
                cv2.circle(page, point, 9, (0, 0, 255), 1)
                if month <= 12 and code not in {"factory", "CC", "MC"}:
                    expected.add((date(2027, month, day), code))
        for extension in ("png", "jpg"):
            path = tmp_path / f"calendar.{extension}"
            cv2.imwrite(str(path), page)
            result = reader.recognize(path, fallback_year=2027)
            assert {(c.day, c.waste) for c in result.collections} == expected


def test_cyan_pixels_inside_glass_and_commercial_icon_are_not_plastic():
    from manager_rifiuti.ecocalendario import printed_symbols

    cell = np.full((26, 80, 3), 255, np.uint8)
    cell[4:22, 6:23] = (175, 111, 70)
    cell[4:22, 23:40] = (160, 124, 24)
    cell[8:17, 26:36] = (236, 223, 178)
    assert printed_symbols(cell) == {"V"}


def test_wrong_day_numbers_stop_import():
    import pytest

    from manager_rifiuti.ecocalendario import read_print

    image = np.full((1200, 170, 3), 255, np.uint8)
    layout = ([(5, 15, 120, 27)], 27)
    with pytest.raises(ValueError, match="Giorni"):
        list(read_print(image, layout, 2027, [1], lambda crops: ["4"] * len(crops)))


def test_six_headers_can_be_second_semester():
    from manager_rifiuti.ecocalendario import read_months
    from manager_rifiuti.recognizer import MONTHS

    image = np.zeros((10, 60, 3), np.uint8)
    rects = [(10*i, 0, 10, 10) for i in range(6)]
    labels = ["Luglio", "Agosto", "Settembre", "", "Novembre", "Dicembre"]
    assert read_months(image, rects, lambda crops: labels, MONTHS) == list(range(7, 13))


def test_metal_shades_with_red_border_and_white_letter():
    from manager_rifiuti.ecocalendario import printed_symbols

    for bgr in [(216, 165, 19), (248, 180, 0), (198, 140, 62), (238, 195, 59)]:
        for x in (13, 19):
            cell = np.full((26, 78, 3), 255, np.uint8)
            cv2.circle(cell, (x, 13), 10, (0, 0, 255), -1)
            cv2.circle(cell, (x, 13), 9, bgr, -1)
            cv2.putText(cell, "M", (x-5, 17), 0, .4, (255, 255, 255), 2)
            assert printed_symbols(cell) == {"M"}


def test_metal_legend_and_commercial_exclusion():
    from manager_rifiuti.ecocalendario import metal_ink, printed_symbols

    image = np.full((1296, 963, 3), 255, np.uint8)
    layout = ([(75, 221, 126, 27)], 27.2)
    assert metal_ink(image, layout) is None
    shade = (151, 110, 31)
    cv2.circle(image, (385, 1144), 10, shade, -1)
    ink = metal_ink(image, layout)
    assert ink is not None
    cell = np.full((26, 78, 3), 255, np.uint8)
    cv2.circle(cell, (13, 13), 9, shade, -1)
    assert printed_symbols(cell, ink) == {"M"}
    cv2.circle(cell, (13, 13), 9, (175, 111, 70), -1)
    cv2.circle(cell, (32, 13), 9, shade, -1)
    assert printed_symbols(cell, ink) == {"V"}

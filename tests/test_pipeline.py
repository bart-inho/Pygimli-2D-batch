import struct
import sys
import tempfile
import types
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import numpy as np
from openpyxl import load_workbook
from PIL import Image

from ertlib.basemap import orthophoto
from ertlib.plots import Res, data_fit_ticks, draw_map, planche_page, plt, save_figure, section_limits
from ertlib.rawio import read_rpp, read_survey
from ertlib.topography import export_gps, parse_gps, read_workbook
from parse_topo import main as parse_topo_main
from run_batch import main as run_batch_main


def sample_survey(directory):
    stem = "SURVEY_wsn_5m_96_NS"
    gps = directory / f"{stem}_topo.txt"
    gps.write_text("\n".join(
        f"{n} {2600000 + (n - 1) * 5} 1200000 450"
        for n in range(1, 97)
    ))
    raw = directory / f"{stem}.rpp"
    block = bytearray(4096)
    for index, electrode in enumerate((1, 4, 2, 3)):
        struct.pack_into("<ii", block, 0x100 + index * 0x28, 2, electrode)
    for offset, value in ((0x260, 0), (0x268, 2000), (0x270, 1000),
                          (0x320, 10 * np.pi), (0x328, 20 * np.pi), (0x330, 0.2)):
        struct.pack_into("<d", block, offset, value)
    raw.write_bytes(block)
    return gps, raw


class PipelineTests(unittest.TestCase):
    def test_only_skips_other_project_workbooks_before_loading(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            topo_dir = project / "topo"
            data_dir = project / "data"
            topo_dir.mkdir()
            data_dir.mkdir()
            gps, raw = sample_survey(topo_dir)
            raw.rename(data_dir / raw.name)
            export_gps(gps, topo_dir)
            (topo_dir / "OLD_PROJECT.xlsx").write_bytes(b"invalid workbook")
            process = types.SimpleNamespace(Params=lambda **kwargs: kwargs)
            with patch.dict(sys.modules, {"ertlib.process": process}), \
                 patch("run_batch.current_result", return_value=False):
                self.assertEqual(run_batch_main(["--project", str(project),
                                                 "--only", "SURVEY", "--stage", "plots"]), 1)

    def test_project_directory_and_raw_filename_diagnostic(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            topo_dir = project / "topo"
            data_dir = project / "data"
            topo_dir.mkdir()
            data_dir.mkdir()
            gps, raw = sample_survey(topo_dir)
            raw.rename(data_dir / "SURVEY_wsn_5m_48_NS.rpp")
            parse_topo_main(["--project", str(project)])
            workbook, = topo_dir.glob("*.xlsx")
            with self.assertRaisesRegex(ValueError, "available: SURVEY_wsn_5m_48_NS.rpp"):
                read_workbook(workbook, data_dir, topo_dir)
            book = load_workbook(workbook)
            book["Survey"]["C7"] = "SURVEY_wsn_5m_48_NS.rpp"
            book.save(workbook)
            book.close()
            survey, _ = read_workbook(workbook, data_dir, topo_dir)
            self.assertEqual(survey.path, data_dir / "SURVEY_wsn_5m_48_NS.rpp")

    def test_round_trip_and_manual_numbering(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            gps, raw = sample_survey(directory)
            workbook, = export_gps(gps, directory)
            survey, topo = read_workbook(workbook, directory, directory)
            self.assertEqual((survey.array, survey.electrodes, survey.spacing), ("WSN", 96, 5))
            self.assertEqual((topo.electrode_id[0], topo.electrode_id[-1]), (1001, 1096))
            self.assertEqual(len(read_rpp(raw)), 1)
            self.assertEqual(read_survey(survey, topo).a.iloc[0], 1)
            book = load_workbook(workbook)
            book["Electrodes"]["A2"], book["Electrodes"]["A3"] = 1002, 1001
            book.save(workbook)
            export_gps(gps, directory)  # Existing operator edits must survive.
            _, edited = read_workbook(workbook, directory, directory)
            self.assertEqual(list(edited.raw_electrode[:2]), [2, 1])
            self.assertEqual(read_survey(survey, edited).a.iloc[0], 2)

    def test_project_metadata_from_raw_filename_and_workbook_override(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            gps, raw = sample_survey(directory)
            raw.rename(directory / "26187_MUNCH_Champéry_wsn_5m_96_NS.rpp")
            workbook, = export_gps(gps, directory)
            book = load_workbook(workbook)
            book["Survey"]["C7"] = "26187_MUNCH_Champéry_wsn_5m_96_NS.rpp"
            book.save(workbook)
            book.close()
            survey, _ = read_workbook(workbook, directory, directory)
            self.assertEqual((survey.project, survey.place, survey.client, survey.orientation),
                             ("26187 MUNCH", "Champéry", "", "NS"))
            book = load_workbook(workbook)
            book["Survey"]["C10"] = "Custom project"
            book["Survey"]["C11"] = "Custom place"
            book.save(workbook)
            book.close()
            survey, _ = read_workbook(workbook, directory, directory)
            self.assertEqual((survey.project, survey.place), ("Custom project", "Custom place"))

    def test_multiple_profiles_and_electrode_counts(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            path = directory / "field.txt"
            lines = []
            for profile, first, last in ((1, 1, 96), (2, 1, 96),
                                         (3, 25, 72), (4, 1, 192)):
                for n in range(first, last + 1):
                    lines.append(f"{profile * 1000 + n} {2500000 + profile * 10000 + n * 5} 1180000 400")
            path.write_text("\n".join(lines))
            groups = parse_gps(path)
            self.assertEqual([len(groups[str(n)]) for n in range(1, 5)], [96, 96, 48, 192])
            outputs = export_gps(path, directory)
            self.assertEqual(len(outputs), 4)
            profile3 = next(p for p in outputs if "profile_3" in p.name)
            book = load_workbook(profile3)
            self.assertEqual((book["Electrodes"]["A2"].value, book["Electrodes"]["A49"].value),
                             (3025, 3072))
            self.assertEqual((book["Electrodes"]["B2"].value, book["Electrodes"]["C2"].value), (25, 0))
            book["Survey"]["C7"] = "profile3.rpp"
            book["Survey"]["C8"] = "dd"
            book.save(profile3)
            book.close()
            (directory / "profile3.rpp").touch()
            survey, topo = read_workbook(profile3, directory, directory)
            self.assertEqual((survey.electrodes, survey.spacing), (48, 5))
            self.assertEqual(topo.electrode_id[-1], 3072)

    def test_restarted_plain_numbering_creates_another_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "gps.txt"
            path.write_text("\n".join(f"{n} {e + n * 5} 1180000 400"
                                      for e in (2500000, 2510000) for n in range(1, 5)))
            groups = parse_gps(path)
            self.assertEqual([len(group) for group in groups.values()], [4, 4])
            outputs = export_gps(path, Path(folder))
            book = load_workbook(outputs[1], read_only=True)
            self.assertEqual(book["Electrodes"]["A2"].value, 2001)
            book.close()

    def test_data_fit_ticks_are_sparse_and_decimal(self):
        self.assertEqual(data_fit_ticks((15, 250)), [20, 50, 100, 200])
        self.assertLessEqual(len(data_fit_ticks((5, 5000))), 4)

    def test_minimap_marks_every_24th_electrode(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            gps, _ = sample_survey(directory)
            workbook, = export_gps(gps, directory)
            _, topo = read_workbook(workbook, directory, directory)
            fig, ax = plt.subplots()
            try:
                draw_map(ax, topo)
                markers, = [line for line in ax.lines if line.get_markerfacecolor() == "white"]
                marked = [0, *range(23, len(topo.elec_e), 24)]
                np.testing.assert_array_equal(markers.get_xdata(), topo.elec_e[marked])
                np.testing.assert_array_equal(markers.get_ydata(), topo.elec_n[marked])
            finally:
                plt.close(fig)

    def test_orthophoto_requests_lv95_and_reuses_cache(self):
        pixels = BytesIO()
        Image.new("RGB", (8, 8), "green").save(pixels, format="JPEG")
        bounds = (2536200.0, 1179700.0, 2536800.0, 1180300.0)
        with tempfile.TemporaryDirectory() as folder:
            with patch("ertlib.basemap.urllib.request.urlopen", return_value=BytesIO(pixels.getvalue())) as fetch:
                image = orthophoto(bounds, Path(folder), pixels=8)
            self.assertEqual(image.shape, (8, 8, 3))
            query = parse_qs(urlsplit(fetch.call_args.args[0].full_url).query)
            self.assertEqual(query["CRS"], ["EPSG:2056"])
            self.assertEqual(query["LAYERS"], ["ch.swisstopo.swissimage-product"])
            self.assertEqual(query["BBOX"], ["2536200.00,1179700.00,2536800.00,1180300.00"])
            with patch("ertlib.basemap.urllib.request.urlopen", side_effect=OSError("offline")) as fetch:
                self.assertEqual(orthophoto(bounds, Path(folder), pixels=8).shape, (8, 8, 3))
                fetch.assert_not_called()

    def test_planche_is_landscape_and_bilingual(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            gps, _ = sample_survey(directory)
            workbook, = export_gps(gps, directory)
            survey, topo = read_workbook(workbook, directory, directory)
            gx = np.arange(-10, topo.x[-1] + 11)
            gz = np.arange(350, 460)
            grid = np.full((len(gz), len(gx)), 100.0)
            positions = np.arange(25, 70)
            measurements = {"a": positions, "b": positions + 3,
                            "m": positions + 1, "n": positions + 2}
            res = Res(survey.key, survey,
                      {"n_raw": len(positions), "n_used": len(positions),
                       "chi2": 1.0, "rms_pct": 3.0,
                       "params": {"lam": 20, "rel_err": 0.03, "abs_u_err": 0.0001}},
                      {"gx": gx, "gz": gz, "rho_grid": grid, "cov_grid": np.zeros_like(grid),
                       "elec_x": topo.x, "elec_z": topo.elec_z, "electrode_id": topo.electrode_id,
                       **measurements})
            model_x, model_y = section_limits(res)
            pseudo_x, pseudo_y = section_limits(res, "pseudo")
            self.assertEqual(model_x, pseudo_x)
            self.assertLess(model_x[0], topo.x[0])
            self.assertGreater(model_x[1], topo.x[-1])
            self.assertGreater(model_y[0], gz[0])
            self.assertGreater(pseudo_y[0], gz[0])
            self.assertGreater(model_y[1], topo.elec_z.max())
            out = directory / "2_planche" / "test.png"
            out.parent.mkdir()
            labels = []

            def capture(fig, path):
                labels.extend(item.get_text() for item in fig.texts)
                save_figure(fig, path)

            with patch("ertlib.plots.orthophoto", return_value=None), \
                 patch("ertlib.plots.save_figure", side_effect=capture):
                planche_page(res, topo, (20, 500), out)
                self.assertIn("Résistivité inversée", " ".join(labels))
                labels.clear()
                planche_page(res, topo, (20, 500), out, lang="eng")
                self.assertIn("Inverted resistivity", " ".join(labels))
            with Image.open(out) as image:
                self.assertGreater(image.width, image.height)


if __name__ == "__main__":
    unittest.main()

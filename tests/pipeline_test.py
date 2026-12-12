"""Run with python -m unittest discover -s tests -p '*_test.py'."""

import argparse
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from pxr import Usd

from usd_tool import USDTool


class PipelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name).resolve()
        self.source = self.directory / "scene.usda"
        self.source.write_text('#usda 1.0\n(\n subLayers = [@./nested.usda@]\n)\ndef Xform "Root" {}\n')
        (self.directory / "nested.usda").write_text('#usda 1.0\ndef Xform "Nested" {}\n')
        self.sibling = self.directory / "scene.usdz"
        self.sibling.write_bytes(b"unrelated sibling")
        self.output = self.directory / "final.usdz"
        self.output.write_bytes(b"previous output")
        (self.directory / "conditioned_scene.usdz").write_bytes(b"previous conditioned output")

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.directory.iterdir()}

    def pipeline(self, source, *options, success=True):
        before = self.snapshot()
        result = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve().parents[1] / "usd_tool.py"),
             "pipeline", str(source), str(self.output), *options],
            cwd=self.directory, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        after = self.snapshot()
        if success:
            del before[self.output.name], after[self.output.name]
        self.assertEqual(before, after)

    def test_layer_dependencies_and_conditioning(self):
        for options in ([], ["--condition", "-d", "off"]):
            self.pipeline(self.source, *options)
            with zipfile.ZipFile(self.output) as package:
                self.assertEqual(package.namelist()[0], "scene.usda")
                self.assertIn("nested.usda", package.namelist())
            stage = Usd.Stage.Open(str(self.output))
            self.assertTrue(stage.GetPrimAtPath("/Nested"))
            del stage

    def test_binary_layer_and_existing_package(self):
        binary = self.source.with_suffix(".usdc")
        stage = Usd.Stage.CreateNew(str(binary))
        stage.DefinePrim("/Cube", "Cube")
        stage.GetRootLayer().Save()
        del stage
        self.pipeline(binary)
        self.assertTrue(Usd.Stage.Open(str(self.output)))
        original = self.directory / "original.usdz"
        original.write_bytes(self.output.read_bytes())
        self.pipeline(original)
        self.assertEqual(original.read_bytes(), self.output.read_bytes())
        self.pipeline(self.output, success=False)

    @unittest.skipUnless(shutil.which("usdchecker"), "system usdchecker unavailable")
    def test_real_arkit_validation(self):
        valid = self.directory / "valid.usda"
        valid.write_text('#usda 1.0\n(\n defaultPrim = "Root"\n metersPerUnit = 1\n upAxis = "Y"\n)\n'
                         'def Xform "Root" {}\n')
        self.pipeline(valid, "--ios12", "--validate")
        self.pipeline(self.source, "--validate", success=False)

    def test_bad_input_never_replaces_output(self):
        self.pipeline(self.sibling, success=False)
        self.source.write_text("invalid USD")
        self.pipeline(self.source, success=False)
        self.source.write_text('#usda 1.0\n(\n subLayers = [@./missing.usda@]\n)\n')
        self.pipeline(self.source, success=False)
        unaligned = self.directory / "unaligned.usdz"
        with zipfile.ZipFile(unaligned, "w") as archive:
            archive.write(self.directory / "nested.usda", "nested.usda")
        self.pipeline(unaligned, success=False)

    def test_failed_validation_preserves_output(self):
        before = self.snapshot()
        args = argparse.Namespace(input=self.source, output=self.output, ios12=False,
                                  validate=True, condition=False)
        tool = USDTool()
        with patch.object(tool, "validate", return_value=1) as validate:
            self.assertEqual(tool.pipeline(args), 1)
            validate.assert_called_once()
        self.assertEqual(before, self.snapshot())

    @unittest.skipUnless(shutil.which("usdzip") and shutil.which("usdchecker"),
                         "converter requires usdzip and usdchecker")
    def test_real_obj_conversion_preserves_sibling(self):
        obj = self.source.with_suffix(".obj")
        obj.write_text("o Triangle\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 1\nf 1//1 2//1 3//1\n")
        self.pipeline(obj)
        self.assertTrue(Usd.Stage.Open(str(self.output)))

    def test_partial_converter_output_only_touches_staging(self):
        obj = self.source.with_suffix(".obj")
        obj.write_text("v 0 0 0\n")
        before = self.snapshot()
        args = argparse.Namespace(input=obj, output=self.output, ios12=False,
                                  validate=False, condition=False)

        def fail_conversion(command, check):
            self.assertIn("-useObjMtl", command)
            Path(command[-1]).write_bytes(b"partial output")
            raise subprocess.CalledProcessError(1, command)

        with patch("usd_tool.subprocess.run", side_effect=fail_conversion) as convert:
            self.assertEqual(USDTool().pipeline(args), 1)
            convert.assert_called_once()
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()

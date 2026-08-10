import io
import tempfile
import unittest
from pathlib import Path

from gdrive_toolkit.cli import UploadProgressPrinter
from gdrive_toolkit.drive import count_local_upload_files


class LocalUploadProgressTest(unittest.TestCase):
    def test_count_local_upload_files_counts_nested_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "payload"
            source.mkdir()
            (source / "a.txt").write_text("a", encoding="utf-8")
            (source / "empty").mkdir()
            nested = source / "nested"
            nested.mkdir()
            (nested / "b.txt").write_text("b", encoding="utf-8")

            self.assertEqual(count_local_upload_files(source), 2)

    def test_upload_progress_prints_total_file_object_percent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "payload"
            source.mkdir()
            file_path = source / "a.txt"
            file_path.write_text("a", encoding="utf-8")
            stream = io.StringIO()
            printer = UploadProgressPrinter(source, stream, total_files=2)

            printer(file_path, 5, 10)

            self.assertEqual(
                stream.getvalue(),
                "\ruploading 25.0% total (0/2 files done) payload/a.txt: 50.0% (5 B/10 B)",
            )

    def test_upload_progress_prints_completed_files_over_total(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "payload"
            source.mkdir()
            file_path = source / "a.txt"
            file_path.write_text("a", encoding="utf-8")
            stream = io.StringIO()
            printer = UploadProgressPrinter(source, stream, total_files=2)

            printer(file_path, 10, 10)

            self.assertEqual(
                stream.getvalue(),
                "\ruploaded 1/2 files (50.0%) payload/a.txt\n",
            )


if __name__ == "__main__":
    unittest.main()

import unittest

from gdrive_toolkit.ids import extract_drive_id


class ExtractDriveIdTest(unittest.TestCase):
    def test_extract_raw_id(self):
        self.assertEqual(extract_drive_id("abc_123-XYZ"), "abc_123-XYZ")

    def test_extract_folder_url(self):
        url = "https://drive.google.com/drive/folders/1FolderId_abc?usp=sharing"
        self.assertEqual(extract_drive_id(url), "1FolderId_abc")

    def test_extract_file_url(self):
        url = "https://drive.google.com/file/d/1FileId_abc/view?usp=sharing"
        self.assertEqual(extract_drive_id(url), "1FileId_abc")

    def test_extract_open_id_url(self):
        url = "https://drive.google.com/open?id=1OpenId_abc"
        self.assertEqual(extract_drive_id(url), "1OpenId_abc")


if __name__ == "__main__":
    unittest.main()

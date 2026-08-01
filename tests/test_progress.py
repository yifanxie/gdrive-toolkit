import unittest

from gdrive_toolkit.drive import execute_chunked_request


class FakeStatus:
    def __init__(self, uploaded, total):
        self.resumable_progress = uploaded
        self.total_size = total


class FakeRequest:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def next_chunk(self):
        return self.chunks.pop(0)


class ExecuteChunkedRequestProgressTest(unittest.TestCase):
    def test_reports_chunk_progress(self):
        events = []
        request = FakeRequest(
            [
                (FakeStatus(5, 10), None),
                (FakeStatus(10, 10), {"id": "uploaded"}),
            ]
        )

        response = execute_chunked_request(
            request,
            progress=lambda uploaded, total: events.append((uploaded, total)),
            total_size=10,
        )

        self.assertEqual(response, {"id": "uploaded"})
        self.assertEqual(events, [(5, 10), (10, 10)])

    def test_reports_completion_when_final_chunk_has_no_status(self):
        events = []
        request = FakeRequest([(None, {"id": "uploaded"})])

        execute_chunked_request(
            request,
            progress=lambda uploaded, total: events.append((uploaded, total)),
            total_size=10,
        )

        self.assertEqual(events, [(10, 10)])


if __name__ == "__main__":
    unittest.main()

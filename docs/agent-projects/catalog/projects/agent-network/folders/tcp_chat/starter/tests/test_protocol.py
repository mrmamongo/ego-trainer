import unittest

from protocol import feed


class TestProtocol(unittest.TestCase):
    def test_fragmented_utf8_and_multiple_lines(self):
        lines, tail = feed(b"", b"\xd1")
        self.assertEqual((lines, tail), ([], b"\xd1"))
        lines, tail = feed(tail, b"\x8f\nb\nc")
        self.assertEqual((lines, tail), (["я", "b"], b"c"))
        self.assertEqual(feed(tail, b"\n"), (["c"], b""))

    def test_spaces_and_empty_line(self):
        self.assertEqual(feed(b"", b"\n a  \n"), ([" a  "], b""))

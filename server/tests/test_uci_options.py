"""The complete extra-options field's public parser, without a defaults stack."""

import pytest

from plyforge_protocol.uci_options import parse_options


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", {}),
        ("   ", {}),
        ("ABC=1 XYZ=2 QWE=3", {"ABC": "1", "XYZ": "2", "QWE": "3"}),
        ("XYZ=5", {"XYZ": "5"}),
        ('"  X "=1', {"  X ": "1"}),
        ('Expr="a=b" Empty= Other=2', {"Expr": "a=b", "Empty": "", "Other": "2"}),
        (r"Move\ Overhead=10 Style=Very\ Solid", {"Move Overhead": "10", "Style": "Very Solid"}),
        (
            '"Move Overhead"=10 Style="Very Solid" Empty= Expr=a=b',
            {"Move Overhead": "10", "Style": "Very Solid", "Empty": "", "Expr": "a=b"},
        ),
        (f"{'N' * 64}={'v' * 256}", {"N" * 64: "v" * 256}),
        (
            r"""Q="say \"hi\" \n" S='a\b"c' T=x\'y""",
            {"Q": 'say "hi" \\n', "S": 'a\\b"c', "T": "x'y"},
        ),
        (
            r'"Value Scale"=1 ValueScale=2 Hash\ Size=3',
            {"Value Scale": "1", "ValueScale": "2", "Hash Size": "3"},
        ),
    ],
)
def test_reads_one_complete_field(text: str, expected: dict[str, str]) -> None:
    assert parse_options(text) == expected


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("Threads=2", "Threads setting"),
        ("hAsH=32", "Hash setting"),
        ("SyzygyPath=/tb", "worker's Syzygy table paths"),
        ("SyzygyProbeLimit=6", "Syzygy tables setting"),
        ('"A=B"=1', "name=value"),
        (r"A\=B=1", "name=value"),
        ('"  "=1', "name=value"),
        ('" Hash "=32', "Hash setting"),
        ('"Threads value 64"=1', "engines read Threads.*Threads setting"),
        ('"Style VALUE x"=1 Style=2', "Style is given twice, also as Style VALUE x"),
        ('" Move  Overhead "=1 "Move Overhead"=2', "given twice"),
        ("Contempt", "name=value"),
        ("=10", "name=value"),
        (f"{'N' * 65}=1", "name=value"),
        (f"Name={'v' * 257}", "at most 256"),
        ("A=1\nB=2", "line breaks"),
        ("A=1\rB=2", "line breaks"),
        ('Style="unclosed', 'Close the " quote in Style="unclosed'),
        ("A=1 Contempt B=2", "not Contempt"),
        ("A=1 a=2", "given twice"),
        ("A=value" + chr(92), r"write \\\\ for a backslash"),
    ],
)
def test_refuses_invalid_fields(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_options(text)

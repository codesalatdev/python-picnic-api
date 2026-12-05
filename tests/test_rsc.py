"""Tests for the React Server Components ("Flight") decoder."""

from python_picnic_api2.models import rsc


def test_decode_resolves_references_and_skips_tagged_rows():
    body = (
        b'1:I["./component.tsx",["chunk"],""]\n'
        b'0:["$","$L1",null,{"child":"$L2","missing":"$undefined"}]\n'
        b'2:{"id":"s1","price":189}\n'
        b':HL["font.woff2","font"]\n'
    )
    assert rsc.decode(body) == [
        "$", None, None, {"child": {"id": "s1", "price": 189}, "missing": None},
    ]


def test_decode_follows_paths_into_element_props():
    body = (
        b'0:{"same":"$1:props:params","first":"$1:props:items:0"}\n'
        b'1:["$","$L2",null,{"params":{"q":"melk"},"items":["a","b"]}]\n'
    )
    assert rsc.decode(body) == {"same": {"q": "melk"}, "first": "a"}


def test_decode_reads_length_prefixed_text_rows():
    # Text rows carry a hex byte length and may contain newlines and multi-byte
    # characters, so they cannot be split on "\n".
    text = "Eerste regel\nTweede – regel".encode()
    body = (
        b'0:{"description":"$1","next":"$2"}\n'
        + b"1:T" + format(len(text), "x").encode() + b"," + text
        + b'2:"after"\n'
    )
    assert rsc.decode(body) == {
        "description": "Eerste regel\nTweede – regel",
        "next": "after",
    }


def test_decode_unescapes_literal_dollar_strings():
    assert rsc.decode(b'0:{"price":"$$5","marker":"$"}\n') == {
        "price": "$5",
        "marker": "$",
    }

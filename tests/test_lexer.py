import pytest

from emberlang.errors import CompileError
from emberlang.lexer import tokenize


def kinds(source):
    return [t.kind for t in tokenize(source)]


def test_empty_source_is_just_eof():
    assert kinds("") == ["eof"]
    assert kinds("   \n\t\r\n  ") == ["eof"]


def test_punctuation_and_two_character_operators():
    assert kinds("( ) { } [ ] , . ; + - * / % ! = < >")[:-1] == list("(){}[],.;+-*/%!=<>")
    assert kinds("== != <= >= ..")[:-1] == ["==", "!=", "<=", ">=", ".."]


def test_keywords_are_not_identifiers():
    assert kinds("let letter fn fnord") == ["let", "ident", "fn", "ident", "eof"]


def test_integers_and_floats():
    tokens = tokenize("12 3.5 007 1.")
    assert [(t.kind, t.value) for t in tokens[:3]] == [("int", 12), ("float", 3.5), ("int", 7)]
    assert [t.kind for t in tokens[3:]] == ["int", ".", "eof"]  # "1." is not a float


def test_range_after_a_number_is_not_a_float():
    assert kinds("1..5") == ["int", "..", "int", "eof"]
    assert kinds("1.5..2.5") == ["float", "..", "float", "eof"]


def test_string_escapes():
    (token, _) = tokenize(r'"a\n\t\r\\\"\0\u{48}\u{1F525}"')
    assert token.value == 'a\n\t\r\\"\0H\U0001f525'


def test_unicode_and_emoji_inside_strings_and_comments():
    tokens = tokenize('// café \U0001f600\n"héllo \U0001f600 世界"')
    assert tokens[0].value == "héllo \U0001f600 世界"
    assert (tokens[0].line, tokens[0].col) == (2, 1)


def test_positions_count_lines_and_columns_from_one():
    tokens = tokenize("let x\n  = 10;")
    assert [(t.text, t.line, t.col) for t in tokens[:4]] == [
        ("let", 1, 1),
        ("x", 1, 5),
        ("=", 2, 3),
        ("10", 2, 5),
    ]


def test_windows_line_endings_and_byte_order_mark():
    tokens = tokenize("﻿print 1;\r\nprint 2;\r\n")
    assert [(t.kind, t.line, t.col) for t in tokens if t.kind == "print"] == [
        ("print", 1, 1),
        ("print", 2, 1),
    ]


def test_comments_are_skipped_and_block_comments_keep_line_numbers():
    tokens = tokenize("1 // one\n/* two\nlines */ 2 /**/ 3")
    assert [(t.value, t.line) for t in tokens[:-1]] == [(1, 1), (2, 3), (3, 3)]


@pytest.mark.parametrize(
    ("source", "message", "where"),
    [
        ('"abc', "this string is never closed", (1, 1)),
        ('let s = "abc\nprint 1;', "this string is never closed", (1, 9)),
        ("/* never", "this block comment is never closed", (1, 1)),
        ("let a = 1 @ 2;", "unexpected character '@'", (1, 11)),
        ('"bad \\q escape"', "unknown escape sequence in string", (1, 6)),
        ('"\\u{D800}"', "unknown escape sequence in string", (1, 2)),
        ('"\\u{110000}"', "unknown escape sequence in string", (1, 2)),
        ('"\\u{}"', "unknown escape sequence in string", (1, 2)),
        ("9" * 301, "this number literal is too long", (1, 1)),
        ("x = \x00;", "unexpected character '\\x00'", (1, 5)),
        ("let é = 1;", "unexpected character 'é'", (1, 5)),
    ],
)
def test_lexical_errors(source, message, where):
    with pytest.raises(CompileError) as info:
        tokenize(source)
    first = info.value.diagnostics[0]
    assert first.message == message
    assert (first.line, first.col) == where


def test_several_lexical_errors_are_reported_together_but_capped():
    with pytest.raises(CompileError) as info:
        tokenize("@ # $")
    assert len(info.value.diagnostics) == 3
    with pytest.raises(CompileError) as info:
        tokenize("@" * 500)
    assert len(info.value.diagnostics) == 20


def test_one_megabyte_of_source_lexes():
    source = "print 12345;\n" * 80_000
    assert len(source) > 1_000_000
    assert len(tokenize(source)) == 80_000 * 3 + 1

#!/usr/bin/env python3
"""Verify the offline syntax sheet: anchors, every displayed listing, types and output.

Run: python3 roadmap/tools/test_cpp_syntax.py [--compiler clang++]
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


PAGE = Path(__file__).resolve().parents[1] / "cpp_syntax.html"


@dataclass(frozen=True)
class Case:
    check: str = "true"
    scope: str = "body"  # body fragment, declarations, or complete program
    stdin: str = ""
    stdout: str = ""
    types: str = ""


CASES = {
    "program": Case(scope="program", stdout="7\n"),
    "values": Case("left == 6 && order == 2 && !empty"),
    "literals": Case("count == 1000 && flags == 10 && rate == .25 && grade == 'A' "
                     "&& sizeof(text) == 2 && text[0] == grade && text[1] == 0"),
    "arithmetic": Case("a == 2.0 && b == 2.5 && rest == 1"),
    "conditions": Case("!full && stop && free == 0"),
    "bits": Case("enabled && write == 2u && flags == 1u"),
    "branch": Case("sold && left == 0"),
    "names": Case("row == 3", "declarations", types="same_type<cinema::Row, int>"),
    "enums": Case("can_sell && ticket == Ticket::free && ticket != Ticket::sold"),
    "constants": Case("current == 12 && capacity == 24", "declarations"),
    "function-forms": Case("twice() == 2 && twice(3) == 6 && twice(1.5) == 3.0", "declarations",
                           types="same_type<decltype(twice(1)), int> && same_type<decltype(twice(1.5)), double>"),
    "templates": Case("count == 5 && price == 3.0", "declarations"),
    "function": Case("can_sell(5, 2) && !can_sell(1, 2) && !can_sell(5, 0)", "declarations"),
    "switch": Case("value == 5"),
    "loop": Case("sales[0] == 3 && sales[1] == 2 && sales[2] == 5 && total == 0"),
    "input": Case('command == "READ" && title == "C++ Primer"', stdin="READ C++ Primer\n", stdout="C++ Primer\n"),
    "iterators": Case("seats == std::vector<int>{12, 15, 18} && it == seats.begin() + 1"),
    "associative": Case("!known && votes.size() == 1 && it != votes.end() && it->second == 2"),
    "optional": Case("score.has_value() && shown == 0 && *score == 0"),
    "reference": Case("copy == 8 && same == 2 && view == 2 && &same == &left && &view == &left"),
    "pointer-const": Case("a == 5 && view == &b && *view == 7 && fixed == &a",
                          types="same_type<decltype(view), const int*> && same_type<decltype(fixed), int* const>"),
    "pointer": Case("left == 2 && p == nullptr"),
    "auto": Case("stock == 6 && copy == 5 && &edit == &stock && &view == &stock",
                 types="same_type<decltype(copy), int> && same_type<decltype(edit), int&> && "
                       "same_type<decltype(view), const int&>"),
    "bindings": Case("row == 2 && number == 9 && r == 2 && n == 8 && &n == &seat.second && "
                     "&number != &seat.second && seat.first == 2"),
    "lambdas": Case("fits(350) && !fits(800) && count == 2"),
    "lambdas/2": Case("a == 2 && b == 7 && left == 7 && trial() == 1 && left == 7"),
    "library": Case('name == "Anna" && sales == std::vector<int>{2, 1, 4, 5} && p == &sales', "program"),
    "vector-access": Case("a == std::vector<int>{7, 7, 7} && n == 2 && b.at(0) == 9 && last == 7"),
    "exceptions": Case("rejected"),
}


class Sheet(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids, self.anchors, self.nav_links = Counter(), [], set()
        self.pre, self.nav, self.in_caption = False, False, False
        self.sections, self.examples = Counter(), {}
        self.section = self.key = None
        self.caption = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids[a["id"]] += 1
        if tag == "nav":
            self.nav = True
        elif tag == "section":
            self.section = a["aria-labelledby"]
            if self.section in self.sections:
                raise ValueError(f"duplicate section: {self.section}")
            self.sections[self.section] = 0
        elif tag == "figure":
            self.caption = ""
        elif tag == "figcaption":
            self.in_caption = True
        elif tag == "a" and a.get("href", "").startswith("#"):
            target = a["href"][1:]
            self.anchors.append(target)
            if self.nav:
                self.nav_links.add(target)
        elif tag == "pre":
            if self.section is None:
                raise ValueError("listing outside its topic")
            self.sections[self.section] += 1
            number = self.sections[self.section]
            self.key = self.section if number == 1 else f"{self.section}/{number}"
            self.examples[self.key] = [self.caption, ""]
            self.pre = True

    def handle_data(self, data):
        if self.pre:
            self.examples[self.key][1] += data
        if self.in_caption:
            self.caption += data

    def handle_endtag(self, tag):
        if tag == "pre":
            self.pre = False
        elif tag == "figcaption":
            self.in_caption = False
        elif tag == "section":
            self.section = None
        elif tag == "nav":
            self.nav = False

    def verify(self):
        if bad := sorted(id_ for id_, n in self.ids.items() if n != 1):
            raise ValueError(f"duplicate ids: {bad}")
        if bad := sorted((set(self.anchors) | set(self.sections)) - self.ids.keys()):
            raise ValueError(f"broken local anchors: {bad}")
        if bad := sorted(self.sections.keys() - self.nav_links):
            raise ValueError(f"missing topics in navigation: {bad}")
        if bad := sorted(k for k, n in self.sections.items() if not n):
            raise ValueError(f"topics without a listing: {bad}")
        if bad := sorted(self.examples.keys() ^ CASES.keys()):
            raise ValueError(f"HTML listings and regression cases differ: {bad}")


def build_source(caption, code, case):
    # A missing include must not be masked by a previous example or the harness.
    headers = re.findall(r"<([a-z][a-z0-9_]*)>", caption)
    prefix = "".join(f"#include <{header}>\n" for header in headers)
    checks = ""
    if case.types:
        prefix += ("template<class A, class B> inline constexpr bool same_type = false;\n"
                   "template<class A> inline constexpr bool same_type<A, A> = true;\n")
        checks += f"static_assert({case.types});\n"
    if case.check != "true":
        checks += f"if (!({case.check})) return 1;\n"
    if case.scope == "program":
        if not checks:
            return code
        body, brace, tail = code.rpartition("}")
        if not brace or tail.strip():
            raise ValueError("unexpected end of a complete example")
        return prefix + body + "\n" + checks + "}"
    if case.scope == "declarations":
        return prefix + code + "\nint main() {\n" + checks + "}\n"
    return prefix + "int main() {\n" + code + "\n" + checks + "}\n"


def verify_case(compiler, folder, edition, key, example):
    case = CASES[key]
    label = f"{key} (C++{edition})"
    exe = Path(folder) / f"{key.replace('/', '-')}-{edition}"
    compiled = subprocess.run(
        [compiler, f"-std=c++{edition}", "-Wall", "-Wextra", "-Werror", "-pedantic-errors",
         "-x", "c++", "-", "-o", str(exe)], input=build_source(*example, case),
        capture_output=True, text=True, timeout=60)
    if compiled.returncode:
        raise RuntimeError(f"{label}:\n{compiled.stderr}")
    actual = subprocess.run([exe], input=case.stdin, capture_output=True, text=True, timeout=5)
    if actual.returncode or actual.stdout != case.stdout or actual.stderr:
        raise RuntimeError(f"{label}: exit={actual.returncode}, stdout={actual.stdout!r} "
                           f"(expected {case.stdout!r}), stderr={actual.stderr!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default=os.environ.get("CXX", "c++"))
    args = parser.parse_args()
    sheet = Sheet()
    sheet.feed(PAGE.read_text(encoding="utf-8"))
    sheet.close()
    sheet.verify()
    with TemporaryDirectory(prefix="cpp-syntax-preview-") as folder, ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(verify_case, args.compiler, folder, edition, key, example)
                   for edition in (20, 23) for key, example in sheet.examples.items()]
        for future in futures:
            future.result()
    print(f"{len(sheet.sections)} topics, {len(sheet.examples)} listings; navigation, C++20 and C++23 OK")


if __name__ == "__main__":
    main()

"""Which files the known file programs change, from their arguments (#118)."""

import re

SED_IN_PLACE_RE = re.compile(r"^(?:-[nErsuz]*i|--in-place)")
PERL_IN_PLACE_RE = re.compile(r"^-[pnlaw0-7sSUuW]*i")
SUFFIX_RE = re.compile(r"^\.\w{1,5}$")
# How a file was changed. A program's output and a removal count only for a file git tracks: a
# test log or a cache folder is no work on the ticket.
AUTHORED, OUTPUT, FOLDER, GIT = "authored", "output", "folder", "git"
AUTHORS = frozenset({"cat", "echo", "printf"})  # their redirect holds text of the command itself


def operands(args: list[str]) -> list[str]:
    at = args.index("--") if "--" in args else len(args)
    return [a for a in args[:at] if a and not a.startswith("-")] + args[at + 1 :]


def edited_in_place(args: list[str], script_flags: str) -> list[str]:
    """The files of `sed -i` or `perl -i`: the operands after the script."""
    files: list[str] = []
    given = skip = False
    for i, arg in enumerate(args):
        if skip or not arg or (i and args[i - 1] == "-i" and SUFFIX_RE.match(arg)):
            skip = False
        elif arg.startswith("--"):
            given = given or arg.startswith(("--expression", "--file"))
            skip = arg in ("--expression", "--file")
        elif arg.startswith("-"):
            skip = arg[-1] in script_flags
            given = given or skip
        else:
            files.append(arg)
    return files if given else files[1:]


def changed(exe: str, args: list[str], fed: list[str] | None, piped: bool) -> dict[str, str]:
    """File -> how a program of the known few changes it. `fed`: behind `xargs` or `find -exec`,
    the folders the names come from; a removal there says nothing about the files. `piped`: it
    reads the output of another command."""
    if exe in ("sed", "gsed") and any(SED_IN_PLACE_RE.match(a) for a in args):
        files, how = edited_in_place(args, "ef"), AUTHORED
    elif exe == "perl" and any(PERL_IN_PLACE_RE.match(a) for a in args):
        files, how = edited_in_place(args, "eE"), AUTHORED
    elif exe == "tee":
        files, how = operands(args), OUTPUT if piped else AUTHORED
    elif exe in ("rm", "mv"):
        files, how = operands(args), OUTPUT
        if exe == "mv" and files:  # the new name of a file is a file git would add
            return {**dict.fromkeys(files[:-1], OUTPUT), files[-1]: AUTHORED}
    elif exe == "cp":
        into = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-t", "--target-directory")]
        files, how = into or operands(args)[-1:], AUTHORED
    else:
        return {}
    if fed is not None and exe in ("rm", "mv"):
        return {}
    if fed is not None and not files:
        return dict.fromkeys(fed, FOLDER)
    return dict.fromkeys(files, how)


def copied(exe: str, args: list[str]) -> tuple[str, ...]:
    """The names `cp` or `mv` gives its files when the last one is a folder."""
    names = [a.rstrip("/").rpartition("/")[2] for a in operands(args)]
    into = any(a in ("-t", "--target-directory") for a in args)
    return tuple(names[1:] if into else names[:-1]) if exe in ("cp", "mv") else ()

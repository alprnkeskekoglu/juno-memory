import argparse

from juno import config
from juno.adapters import gate
from juno.cmd import fix, gateio, write
from juno.core import consolidate, dupcand
from juno.core.errors import USAGE, Refused


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    """`fix --distinct`: record that lines listed as possible duplicates are different ones. No
    line of the file changes; the record names their texts, so a reworded line is judged again."""
    if args.ref is not None or args.text is not None or args.merge:
        raise Refused("--distinct takes no other line, no --merge and no text", USAGE)
    rel, numbers = consolidate.split_merge_ref(args.distinct, "--distinct")
    if len(args.was) != len(numbers):
        raise Refused(f"give one --was per line ({len(numbers)}), in the order of the lines", USAGE)
    seg = write.guard(cfg)
    evidence = gate.anchor(cfg, seg, args.evidence, user_only=False)
    with write.locked(cfg):
        texts: list[str] = []
        for number, was in zip(numbers, args.was, strict=True):
            found, lines, index = fix.locate(cfg, f"{rel}:{number}", was, forget=False)
            texts.append(dupcand.text_of(lines[index]))
        rel = found
        old = gate.read(cfg, dupcand.ACK_FILE)
        fields = {"t": write.today(), "evidence": evidence}
        new = dupcand.add_acks(old, rel, texts, fields)
        res = gate.commit(cfg, seg, "distinct", dupcand.ACK_FILE, new, evidence)
    return gateio.report(res, f"{len(numbers)} lines of {rel} recorded as different in")

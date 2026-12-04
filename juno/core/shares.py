"""Sharing the SessionStart room a hook has left once every block has its own floor.

Core.md and the global rules are protected and come first; each other block gets its usual
size (its floor), and a repo pack either fits whole or leaves a pointer and follows with the
next prompt. What is still free after that is split here among the blocks that were cut short:
an even share each, and what one block does not need goes on to the others still short.
"""

from collections.abc import Mapping


def split(room: int, wants: Mapping[str, int]) -> dict[str, int]:
    """Extra characters per block: at most its want, in all at most `room`, and none left over
    while a block is still short (water-filling, ties to the block named first)."""
    grants = dict.fromkeys(wants, 0)
    short = [name for name, want in wants.items() if want > 0]
    left = max(room, 0)
    while short and left > 0:
        share, rest = divmod(left, len(short))
        for index, name in enumerate(short):
            give = min(share + (1 if index < rest else 0), wants[name] - grants[name])
            grants[name] += give
            left -= give
        short = [name for name in short if grants[name] < wants[name]]
    return grants

#!/usr/bin/env python3
"""Bounded state exploration PoC for H5.i formal pilot."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from typing import Callable, Dict, Iterable, List, Set, Tuple


ACTOR_NONE = "NONE"
WRITER = "WRITER"
RECOVER = "RECOVER"


@dataclass(frozen=True)
class State:
    lock_a_owner: str = ACTOR_NONE
    lock_b_owner: str = ACTOR_NONE
    lock_epoch: int = 0
    waiting_actor: str = ACTOR_NONE
    waiting_on: str = "NONE"
    error_code: str = "NONE"
    retry_counter: int = 0
    in_retry_branch: int = 0
    crc_meta_state: str = "INVALID"
    publish_epoch: int = 0
    consistency_checked: int = 0
    recover_commit_success: int = 0


def _acquire_a(state: State, actor: str) -> List[State]:
    if state.lock_a_owner == ACTOR_NONE:
        return [
            replace(
                state,
                lock_a_owner=actor,
                waiting_actor=ACTOR_NONE,
                waiting_on="NONE",
            )
        ]
    if state.lock_a_owner != actor and state.waiting_actor == ACTOR_NONE:
        return [replace(state, waiting_actor=actor, waiting_on="A")]
    return []


def _acquire_b(state: State, actor: str) -> List[State]:
    if state.lock_a_owner != actor:
        return []
    if state.lock_b_owner == ACTOR_NONE:
        return [
            replace(
                state,
                lock_b_owner=actor,
                waiting_actor=ACTOR_NONE,
                waiting_on="NONE",
            )
        ]
    if state.lock_b_owner != actor and state.waiting_actor == ACTOR_NONE:
        return [replace(state, waiting_actor=actor, waiting_on="B")]
    return []


def writer_acquire_a(state: State) -> List[State]:
    return _acquire_a(state, WRITER)


def writer_acquire_b(state: State) -> List[State]:
    return _acquire_b(state, WRITER)


def recover_acquire_a(state: State) -> List[State]:
    return _acquire_a(state, RECOVER)


def recover_acquire_b(state: State) -> List[State]:
    return _acquire_b(state, RECOVER)


def release_writer_locks(state: State) -> List[State]:
    changed = False
    next_state = state
    if state.lock_a_owner == WRITER:
        next_state = replace(next_state, lock_a_owner=ACTOR_NONE)
        changed = True
    if state.lock_b_owner == WRITER:
        next_state = replace(next_state, lock_b_owner=ACTOR_NONE)
        changed = True
    if changed:
        return [
            replace(
                next_state,
                waiting_actor=ACTOR_NONE,
                waiting_on="NONE",
                lock_epoch=(state.lock_epoch + 1) % 8,
            )
        ]
    return []


def release_recover_locks(state: State) -> List[State]:
    changed = False
    next_state = state
    if state.lock_a_owner == RECOVER:
        next_state = replace(next_state, lock_a_owner=ACTOR_NONE)
        changed = True
    if state.lock_b_owner == RECOVER:
        next_state = replace(next_state, lock_b_owner=ACTOR_NONE)
        changed = True
    if changed:
        return [
            replace(
                next_state,
                waiting_actor=ACTOR_NONE,
                waiting_on="NONE",
                lock_epoch=(state.lock_epoch + 1) % 8,
            )
        ]
    return []


def set_error_etimedout(state: State) -> List[State]:
    if state.error_code == "ETIMEDOUT":
        return []
    return [replace(state, error_code="ETIMEDOUT")]


def set_error_eio(state: State) -> List[State]:
    if state.error_code == "EIO" and state.in_retry_branch == 0:
        return []
    return [replace(state, error_code="EIO", in_retry_branch=0)]


def handle_error(state: State) -> List[State]:
    if state.error_code == "ETIMEDOUT":
        return [
            replace(
                state,
                in_retry_branch=1,
                retry_counter=min(3, state.retry_counter + 1),
            )
        ]
    if state.in_retry_branch == 1:
        return [replace(state, in_retry_branch=0)]
    return []


def clear_error(state: State) -> List[State]:
    if state.error_code == "NONE" and state.in_retry_branch == 0:
        return []
    return [replace(state, error_code="NONE", in_retry_branch=0)]


def crc_invalidate(state: State) -> List[State]:
    if state.crc_meta_state == "INVALID":
        return []
    return [replace(state, crc_meta_state="INVALID")]


def crc_compute(state: State) -> List[State]:
    if state.crc_meta_state != "INVALID":
        return []
    return [replace(state, crc_meta_state="COMPUTED")]


def crc_publish(state: State) -> List[State]:
    if state.crc_meta_state != "COMPUTED":
        return []
    return [
        replace(
            state,
            crc_meta_state="PUBLISHED",
            publish_epoch=state.publish_epoch + 1,
        )
    ]


def crc_observe_valid(state: State) -> List[State]:
    if state.crc_meta_state != "PUBLISHED" or state.publish_epoch <= 0:
        return []
    return [replace(state, crc_meta_state="VALID")]


def recover_check_consistency(state: State) -> List[State]:
    if state.consistency_checked == 1:
        return []
    return [replace(state, consistency_checked=1)]


def recover_commit(state: State) -> List[State]:
    if state.recover_commit_success == 1:
        return []
    if (
        state.consistency_checked == 1
        and state.lock_a_owner == RECOVER
        and state.lock_b_owner == RECOVER
    ):
        return [replace(state, recover_commit_success=1)]
    return []


Transition = Callable[[State], List[State]]
TRANSITIONS: Dict[str, Transition] = {
    "writer_acquire_a": writer_acquire_a,
    "writer_acquire_b": writer_acquire_b,
    "recover_acquire_a": recover_acquire_a,
    "recover_acquire_b": recover_acquire_b,
    "release_writer_locks": release_writer_locks,
    "release_recover_locks": release_recover_locks,
    "set_error_etimedout": set_error_etimedout,
    "set_error_eio": set_error_eio,
    "handle_error": handle_error,
    "clear_error": clear_error,
    "crc_invalidate": crc_invalidate,
    "crc_compute": crc_compute,
    "crc_publish": crc_publish,
    "crc_observe_valid": crc_observe_valid,
    "recover_check_consistency": recover_check_consistency,
    "recover_commit": recover_commit,
}


Invariant = Callable[[State], Tuple[bool, str]]


def inv_lock_order_no_deadlock(state: State) -> Tuple[bool, str]:
    writer_bad = state.lock_b_owner == WRITER and state.waiting_actor == WRITER and state.waiting_on == "A"
    recover_bad = state.lock_b_owner == RECOVER and state.waiting_actor == RECOVER and state.waiting_on == "A"
    deadlock_cycle = (
        state.lock_a_owner == WRITER
        and state.lock_b_owner == RECOVER
        and state.waiting_actor != ACTOR_NONE
    )
    ok = not (writer_bad or recover_bad or deadlock_cycle)
    return ok, "lock order inversion deadlock detected"


def inv_retry_etimedout_only(state: State) -> Tuple[bool, str]:
    ok = not (state.in_retry_branch == 1 and state.error_code != "ETIMEDOUT")
    return ok, "non-ETIMEDOUT error entered retry branch"


def inv_crc_valid_after_publish(state: State) -> Tuple[bool, str]:
    ok = not (state.crc_meta_state == "VALID" and state.publish_epoch <= 0)
    return ok, "CRC VALID visible before publish"


def inv_recover_commit_requires_check(state: State) -> Tuple[bool, str]:
    ok = not (state.recover_commit_success == 1 and state.consistency_checked == 0)
    return ok, "recover commit succeeded without consistency check"


INVARIANTS: Dict[str, Invariant] = {
    "INV_LOCK_ORDER_NO_DEADLOCK": inv_lock_order_no_deadlock,
    "INV_RETRY_ETIMEDOUT_ONLY": inv_retry_etimedout_only,
    "INV_CRC_VALID_AFTER_PUBLISH": inv_crc_valid_after_publish,
    "INV_RECOVER_COMMIT_REQUIRES_CHECK": inv_recover_commit_requires_check,
}


def explore(max_depth: int = 9) -> Tuple[Set[State], Set[str], List[str]]:
    initial = State()
    visited: Set[State] = {initial}
    covered_transitions: Set[str] = set()
    counterexamples: List[str] = []
    queue = deque([(initial, 0)])

    while queue:
        state, depth = queue.popleft()

        for inv_name, inv_fn in INVARIANTS.items():
            ok, message = inv_fn(state)
            if not ok:
                counterexamples.append(f"{inv_name}: {message}; state={state}")

        if depth >= max_depth:
            continue

        for trans_name, trans_fn in TRANSITIONS.items():
            next_states = trans_fn(state)
            if not next_states:
                continue
            covered_transitions.add(trans_name)
            for next_state in next_states:
                if next_state not in visited:
                    visited.add(next_state)
                    queue.append((next_state, depth + 1))

    return visited, covered_transitions, counterexamples


def main() -> None:
    visited, covered, counterexamples = explore(max_depth=9)

    state_space_size = len(visited)
    invariants_checked = len(INVARIANTS)
    transitions_defined = len(TRANSITIONS)
    transitions_covered = len(covered)

    model_pass = int(len(counterexamples) == 0)
    state_space_min_ok = int(state_space_size >= 20)
    transitions_defined_min_ok = int(transitions_defined >= 4)
    transition_coverage_ok = int(
        transitions_defined > 0 and transitions_covered == transitions_defined
    )

    print(f"H5I_MODEL_CHECK_PASS={model_pass}")
    print(f"H5I_STATE_SPACE_SIZE={state_space_size}")
    print(f"H5I_STATE_SPACE_MIN_OK={state_space_min_ok}")
    print(f"H5I_INVARIANTS_CHECKED={invariants_checked}")
    print(f"H5I_TRANSITIONS_DEFINED={transitions_defined}")
    print(f"H5I_TRANSITIONS_COVERED={transitions_covered}")
    print(f"H5I_TRANSITIONS_DEFINED_MIN_OK={transitions_defined_min_ok}")
    print(f"H5I_TRANSITION_COVERAGE_OK={transition_coverage_ok}")
    print(f"H5I_COUNTEREXAMPLE_COUNT={len(counterexamples)}")

    for index, item in enumerate(counterexamples, start=1):
        print(f"COUNTEREXAMPLE_{index}={item}")


if __name__ == "__main__":
    main()

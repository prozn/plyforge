"""Who may do what. Roles stack: an admin is an approver, and an approver a member."""

from http import HTTPStatus

from plyforge.models import Book, DisableLevel, Engine, Role, Test, User
from plyforge.problems import Problem, ValidationIssue

_RANK = {Role.MEMBER: 0, Role.APPROVER: 1, Role.ADMIN: 2}


def has_role(user: User, role: Role) -> bool:
    """Whether the user's role is `role` or one above it."""
    return _RANK[user.role] >= _RANK[role]


def may_revoke_token(user: User, owner_id: int) -> bool:
    """Revoke a worker or API token: its owner, or an admin."""
    return user.id == owner_id or has_role(user, Role.ADMIN)


def may_set_scheduling(user: User) -> bool:
    """Priority and throughput are the approvers': a member's tests keep the values the
    defaults give, and the values an approver set."""
    return has_role(user, Role.APPROVER)


def scheduling_forbidden(setting: str, loc: list[str | int], detail: str) -> Problem:
    """Refuse a change to `setting`, priority or throughput, by someone who may not set
    it, located at where the request gave it: `priority-forbidden` or
    `throughput-forbidden`."""
    type_ = f"{setting}-forbidden"
    return Problem(
        HTTPStatus.FORBIDDEN,
        type_,
        detail,
        errors=[ValidationIssue(loc=loc, msg=detail, type=type_)],
    )


def may_control(user: User, test: Test) -> bool:
    """Pause, resume, finish, cancel, edit or delete: the test's author, or an approver."""
    return test.author_id == user.id or has_role(user, Role.APPROVER)


def may_retry(user: User, test: Test) -> bool:
    """Retry a worker Blocked from the test: whoever may control it, or an Owner of
    either side's Engine, who knows whether its build is fixed."""
    owners = test.dev_engine.owner_ids | test.base_engine.owner_ids
    return may_control(user, test) or user.id in owners


def may_retry_worker(user: User, owner_id: int) -> bool:
    """Retry every Block of a worker at once: its owner, who knows the machine is fixed,
    or an approver."""
    return user.id == owner_id or has_role(user, Role.APPROVER)


def may_retry_block(user: User, owner_id: int, test: Test) -> bool:
    """Retry a worker's Block on one test: whoever may retry all its Blocks, or whoever
    may retry the test's."""
    return may_retry_worker(user, owner_id) or may_retry(user, test)


def disable_level(
    user: User, owner_id: int, current: DisableLevel | None = None
) -> DisableLevel | None:
    """The level at which the user may disable a worker now disabled at `current`: an
    approver's, or its owner's. None when they may not: they are neither, or it is
    already disabled at their level or above. An approver acts as one even on their own
    worker, and may disable at their level a worker its owner disabled, so the owner
    can't undo it."""
    level = None
    if has_role(user, Role.APPROVER):
        level = DisableLevel.APPROVER
    elif user.id == owner_id:
        level = DisableLevel.OWNER
    if level is None or current in {level, DisableLevel.APPROVER}:
        return None
    return level


def may_enable(user: User, owner_id: int, level: DisableLevel) -> bool:
    """Re-enable a disabled worker: only the level that disabled it. Its owner may undo
    their own disable, an approver may undo an approver's, and neither the other's."""
    if level == DisableLevel.OWNER:
        return user.id == owner_id
    return has_role(user, Role.APPROVER)


def may_edit_engine(user: User, engine: Engine) -> bool:
    """Edit the Engine, its Build profiles and credential, add co-owners, archive it:
    its Owners, or an approver."""
    return user.id in engine.owner_ids or has_role(user, Role.APPROVER)


def may_reassign_owners(user: User) -> bool:
    """Remove any Owner of an Engine: approvers. An Owner may remove only themselves."""
    return has_role(user, Role.APPROVER)


def may_delete_book(user: User, book: Book) -> bool:
    """Delete a Book: the member who added it, or an approver."""
    return book.added_by_id == user.id or has_role(user, Role.APPROVER)

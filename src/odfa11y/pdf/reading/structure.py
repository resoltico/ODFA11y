# SPDX-License-Identifier: AGPL-3.0-only
"""Walk the PDF structure tree into nodes with resolved standard roles."""

import re
from dataclasses import dataclass, field
lazy from collections.abc import Iterator

from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    IndirectObject,
    NameObject,
    NumberObject,
    StreamObject,
)

from odfa11y.errors import ToolFailure
from odfa11y.pdf.reading.objects import dictionary, resolve, xref

STANDARD_STRUCTURE_TYPES = {
    "Document",
    "Part",
    "Art",
    "Sect",
    "Div",
    "BlockQuote",
    "Caption",
    "TOC",
    "TOCI",
    "Index",
    "NonStruct",
    "Private",
    "P",
    "H",
    "H1",
    "H2",
    "H3",
    "H4",
    "H5",
    "H6",
    "L",
    "LI",
    "Lbl",
    "LBody",
    "Table",
    "TR",
    "TH",
    "TD",
    "THead",
    "TBody",
    "TFoot",
    "Span",
    "Quote",
    "Note",
    "Reference",
    "BibEntry",
    "Code",
    "Link",
    "Annot",
    "Ruby",
    "Warichu",
    "Figure",
    "Formula",
    "Form",
}


PDF17_NAMESPACE = "http://iso.org/pdf/ssn"
PDF20_NAMESPACE = "http://iso.org/pdf2/ssn"
MATHML_NAMESPACE = "http://www.w3.org/1998/Math/MathML"
PDF20_ONLY_ROLES = {
    "DocumentFragment",
    "Aside",
    "Title",
    "FENote",
    "Sub",
    "Em",
    "Strong",
    "Artifact",
}
PDF17_ONLY_ROLES = {
    "Art",
    "BlockQuote",
    "TOC",
    "TOCI",
    "Index",
    "NonStruct",
    "Private",
    "Quote",
    "Note",
    "Reference",
    "BibEntry",
}
_PDF20_HEADING = re.compile(r"H[1-9][0-9]*")
MAX_ROLE_HOPS = 128
PAIR_LENGTH = 2


class _NamespaceRoles:
    """Resolve explicit namespace chains without importing an unrelated global role map."""

    def __init__(self, root: DictionaryObject) -> None:
        self.default = role_map_of(root)
        declared = resolve(root.get("/Namespaces"))
        self.namespaces = (
            {
                id(value): value
                for entry in declared
                if isinstance((value := resolve(entry)), DictionaryObject)
            }
            if isinstance(declared, ArrayObject)
            else {}
        )
        self.cache: dict[tuple[int, str], str | None] = {}

    def role(self, name: str, element: DictionaryObject) -> tuple[str | None, str | None]:
        if "/NS" not in element:
            return self._default_role(name), None
        namespace = resolve(element.get("/NS"))
        if not isinstance(namespace, DictionaryObject) or id(namespace) not in self.namespaces:
            return None, None
        identifier = namespace.get("/NS")
        return self._resolve(name, namespace), identifier if isinstance(identifier, str) else None

    def _default_role(self, name: str) -> str | None:
        key = (0, name)
        if key not in self.cache:
            self.cache[key] = resolve_role(name, self.default)
        return self.cache[key]

    def _resolve(self, name: str, namespace: DictionaryObject) -> str | None:
        visited: dict[tuple[int, str], None] = {}
        role = None
        while len(visited) < MAX_ROLE_HOPS:
            key = (id(namespace), name)
            if key in self.cache:
                role = self.cache[key]
                break
            if key in visited:
                break
            visited[key] = None
            if _standard_role(name, namespace.get("/NS")):
                role = name
                break
            mappings = resolve(namespace.get("/RoleMapNS"))
            if not isinstance(mappings, DictionaryObject):
                break
            mapping = resolve(mappings.get("/" + name))
            if isinstance(mapping, NameObject):
                role = self._default_role(str(mapping).removeprefix("/"))
                break
            following = self._mapped_pair(mapping)
            if following is None:
                break
            name, namespace = following
        # Cache successful/short terminating chains. A hop-limit refusal is local to
        # the originating role, since a shorter suffix may still resolve.
        if len(visited) < MAX_ROLE_HOPS:
            self.cache.update(dict.fromkeys(visited, role))
        return role

    def _mapped_pair(self, value: object) -> tuple[str, DictionaryObject] | None:
        if isinstance(value, ArrayObject) and len(value) == PAIR_LENGTH:
            name, namespace = (resolve(item) for item in value)
            if (
                isinstance(name, NameObject)
                and isinstance(namespace, DictionaryObject)
                and id(namespace) in self.namespaces
            ):
                return str(name).removeprefix("/"), namespace
        return None


def _standard_role(name: str, namespace: object) -> bool:
    if namespace == PDF17_NAMESPACE:
        return name in STANDARD_STRUCTURE_TYPES
    if namespace == PDF20_NAMESPACE:
        return (
            name in (STANDARD_STRUCTURE_TYPES - PDF17_ONLY_ROLES)
            or name in PDF20_ONLY_ROLES
            or _PDF20_HEADING.fullmatch(name) is not None
        )
    return namespace == MATHML_NAMESPACE


@dataclass(frozen=True, slots=True)
class ObjectReference:
    """An ``/OBJR`` kid: the referenced object and the page it is declared on."""

    object_xref: int | None
    page_xref: int | None


@dataclass(frozen=True, slots=True)
class MarkedContentReference:
    """A marked-content reference kid: the MCID and the page whose content stream holds it."""

    mcid: int
    page_xref: int | None
    stream_xref: int | None = None

    @property
    def identity(self) -> tuple[int | None, int | None]:
        """Page stream or independent Form stream ownership scope."""
        return (self.page_xref if self.stream_xref is None else None, self.stream_xref)


@dataclass(slots=True)
class StructureNode:
    """A structure element with its tag, resolved role, effective page and children."""

    tag: str
    role: str | None
    element: DictionaryObject
    page_xref: int | None = None
    children: list[StructureNode] = field(default_factory=list)
    object_references: list[ObjectReference] = field(default_factory=list)
    marked_content: list[MarkedContentReference] = field(default_factory=list)
    namespace: str | None = None

    def walk(self) -> Iterator[StructureNode]:
        """Yield this node and its descendants in document order.

        Yields
        ------
        StructureNode
            The nodes in preorder.

        """
        pending: list[StructureNode] = [self]
        while pending:
            node = pending.pop()
            yield node
            pending.extend(reversed(node.children))


def role_map_of(root: DictionaryObject) -> dict[str, str]:
    """Read the ``/RoleMap`` of a structure tree root.

    Returns
    -------
    dict[str, str]
        Custom tag to mapped tag, without leading slashes.

    """
    return {
        str(key).removeprefix("/"): str(value).removeprefix("/")
        for key, value in dictionary(root.get("/RoleMap")).items()
    }


def build_tree(root: DictionaryObject, limit: int) -> StructureNode:
    """Build the structure hierarchy, visiting each dictionary once.

    Returns
    -------
    StructureNode
        A synthetic root whose children are the top-level structure elements.

    Elements and their kids together count toward the supplied traversal limit; more raise
    ``ToolFailure``.

    """
    roles = _NamespaceRoles(root)
    top = StructureNode("StructTreeRoot", "StructTreeRoot", root)
    seen: set[int] = set()
    nodes = 0
    work = [0]
    pending: list[tuple[object, StructureNode]] = [(root.get("/K"), top)]
    while pending:
        kids, parent = pending.pop()
        for value in _children(kids, work, limit):
            nodes += 1
            _count(nodes, limit)
            if isinstance(value, DictionaryObject) and isinstance(value.get("/S"), NameObject):
                if id(value) in seen:
                    continue
                seen.add(id(value))
                name = str(value["/S"]).removeprefix("/")
                page = xref(value.get("/Pg"))
                role, namespace = roles.role(name, value)
                node = StructureNode(
                    name,
                    role,
                    value,
                    page if page is not None else parent.page_xref,
                    namespace=namespace,
                )
                parent.children.append(node)
                pending.append((value.get("/K"), node))
            else:
                _add_reference(parent, value)
    return top


def _add_reference(parent: StructureNode, kid: DictionaryObject | int) -> None:
    """Record a marked-content or object reference kid on its structure element.

    Raises
    ------
    ToolFailure
        A stream reference has an unsupported shape.

    """
    if isinstance(kid, int):
        parent.marked_content.append(MarkedContentReference(int(kid), parent.page_xref))
        return
    page = xref(kid.get("/Pg"))
    page = page if page is not None else parent.page_xref
    kind = kid.get("/Type")
    mcid = kid.get("/MCID")
    if kind == "/MCR" and isinstance(mcid, NumberObject):
        stream = kid.get("/Stm")
        if stream is not None and (
            not isinstance(stream, IndirectObject)
            or not isinstance(stream.get_object(), StreamObject)
        ):
            msg = "Cannot inspect a malformed /Stm content reference"
            raise ToolFailure(msg)
        parent.marked_content.append(MarkedContentReference(int(mcid), page, xref(stream)))
    elif kind == "/OBJR":
        parent.object_references.append(ObjectReference(xref(kid.get("/Obj")), page))


def _count(nodes: int, limit: int) -> None:
    if nodes > limit:
        msg = f"Structure tree has more than {limit} elements"
        raise ToolFailure(msg)


def _children(kids: object, work: list[int], limit: int) -> Iterator[DictionaryObject | int]:
    stack: list[tuple[object, bool]] = [(kids, False)]
    active: set[int] = set()
    while stack:
        value, leaving = stack.pop()
        if leaving:
            active.remove(id(value))
            continue
        work[0] += 1
        _count(work[0], limit)
        if isinstance(value, IndirectObject):
            value = value.get_object()
        if isinstance(value, ArrayObject):
            if id(value) in active:
                continue
            _count(work[0] + len(value), limit)
            active.add(id(value))
            stack.append((value, True))
            stack.extend((child, False) for child in reversed(value))
        elif isinstance(value, DictionaryObject | NumberObject):
            yield value


def resolve_role(name: str, role_map: dict[str, str]) -> str | None:
    """Resolve a tag to a standard structure type through the role map.

    Returns
    -------
    str | None
        The standard type, or None when the chain is cyclic or unmapped.

    """
    seen: set[str] = set()
    while name not in STANDARD_STRUCTURE_TYPES:
        if name in seen or name not in role_map:
            return None
        seen.add(name)
        name = role_map[name]
    return name

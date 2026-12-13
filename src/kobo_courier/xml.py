from lxml import etree


def ensure_xml_declaration(content: bytes) -> bytes:
    """
    Return `content` with an XML declaration.

    It is how KPI recognizes the submissions of a ZIP file, see `XFormInstanceFS`.
    """

    content = content.lstrip()
    if content.startswith(b'<?xml'):
        return content
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + content


def get_child(node: etree._Element, name: str) -> etree._Element | None:
    """
    Return the first child called `name`, whatever its namespace, which differs
    from one client to another.
    """

    return next((child for child in node if get_local_name(child) == name), None)


def get_child_text(node: etree._Element, *path: str) -> str | None:
    """
    Return the text of the descendant at `path`. An empty node gives `None`.
    """

    for name in path:
        node = get_child(node, name)
        if node is None:
            return None
    return (node.text or '').strip() or None


def get_local_name(node: etree._Element) -> str | None:
    """
    Return the name of `node` without its namespace, or `None` for a comment or
    a processing instruction.
    """

    if not isinstance(node.tag, str):
        return None
    return etree.QName(node).localname


def parse_xml(content: bytes) -> etree._Element:
    """
    Parse `content` without resolving entities or reaching the network.
    """

    # A parser cannot be shared between threads
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    return etree.fromstring(content, parser)

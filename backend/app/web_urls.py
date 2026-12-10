"""Parse vacancy links without rewriting their displayed or stored values."""
import re
from urllib.parse import urlsplit

from pydantic_core import Url


def parse_web_url(value: object, *, allow_host_forms: bool = False) -> Url:
    """Validate an absolute web URL, or also accept host forms for provenance."""
    if not isinstance(value, str):
        raise ValueError("Expected a web URL.")
    value = value.strip(" ")
    if re.search(r"[\x00-\x20\x7f\\]", value):
        raise ValueError("Invalid whitespace or backslash in a web URL.")
    if re.match(r"(?i)^https?://", value):
        absolute = value
    elif not allow_host_forms or re.match(r"(?i)^https?:|^[a-z][a-z0-9+.-]*://", value):
        raise ValueError("Expected an HTTP or HTTPS URL.")
    else:
        absolute = "https:" + (value if value.startswith("//") else "//" + value)

    # Check the original authority before WHATWG parsing can repair it.
    authority = urlsplit(absolute)
    if (not authority.hostname or "@" in authority.netloc or authority.netloc.endswith(":")
            or (authority.netloc.startswith("[")
                and not re.fullmatch(r"\[[^\]]+\](?::[0-9]+)?", authority.netloc))):
        raise ValueError("Invalid web URL authority.")
    parsed = Url(absolute)
    host = parsed.host.removesuffix(".")
    if not host.startswith("[") and not all(
        re.fullmatch(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?", label)
        for label in host.split(".")
    ):
        raise ValueError("Invalid web URL hostname.")
    return parsed

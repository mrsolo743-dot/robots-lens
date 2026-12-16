"""robots-lens — проверка robots.txt и карт сайта без сети."""

__version__ = "1.0.0"

from .matcher import Matcher, url_to_path  # noqa: E402
from .robots import parse_robots, load_robots  # noqa: E402

__all__ = ["Matcher", "parse_robots", "load_robots", "url_to_path", "__version__"]

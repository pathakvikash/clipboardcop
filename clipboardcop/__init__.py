"""
ClipboardCop - A macOS clipboard monitoring application
Captures clipboard content (text and images) and stores in SQLite
"""

__version__ = "0.1.0"
__author__ = "ClipboardCop"

import logging

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

logger = logging.getLogger(__name__)

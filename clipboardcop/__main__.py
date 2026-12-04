#!/usr/bin/env python3
"""
ClipboardCop - Run daemon as a module
This is the entry point for running the daemon from launchd or CLI
"""

if __name__ == '__main__':
    from clipboardcop.daemon import main
    main()

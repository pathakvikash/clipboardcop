"""
SQLite database operations for clipboard storage
"""

import sqlite3
import hashlib
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple, Dict

logger = logging.getLogger(__name__)


@dataclass
class ClipboardEntry:
    """Represents a clipboard entry"""
    id: Optional[int] = None
    timestamp: Optional[datetime] = None
    content_type: str = "text"  # 'text' or 'image'
    content_hash: str = ""
    content_size: int = 0
    text_content: Optional[str] = None
    image_path: Optional[str] = None
    created_at: Optional[datetime] = None
    pinned: int = 0


@dataclass
class CommandEntry:
    """Represents a command entry (merged by command text hash)"""
    id: Optional[int] = None
    first_run_at: Optional[datetime] = None
    last_run_at: Optional[datetime] = None
    run_count: int = 1
    exit_code: Optional[int] = None
    working_dir: Optional[str] = None
    command_hash: str = ""
    command_text: str = ""
    session_id: Optional[str] = None
    pinned: int = 0


class Database:
    """SQLite database manager for clipboard entries"""
    
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
    
    def _init_db(self) -> None:
        """Initialize database with schema"""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS clipboard_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    content_type TEXT NOT NULL CHECK(content_type IN ('text', 'image')),
                    content_hash TEXT UNIQUE NOT NULL,
                    content_size INTEGER,
                    text_content TEXT,
                    image_path TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # Create indices for efficient queries
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_timestamp 
                ON clipboard_entries(timestamp DESC)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_content_hash 
                ON clipboard_entries(content_hash)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_content_type 
                ON clipboard_entries(content_type)
            """)

            # Command entries table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS command_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    first_run_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    last_run_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    run_count INTEGER DEFAULT 1,
                    exit_code INTEGER,
                    working_dir TEXT,
                    command_hash TEXT UNIQUE NOT NULL,
                    command_text TEXT NOT NULL,
                    session_id TEXT
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_cmd_last_run
                ON command_entries(last_run_at DESC)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_cmd_hash
                ON command_entries(command_hash)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_cmd_run_count
                ON command_entries(run_count DESC)
            """)
            # Add pinned column for existing databases
            try:
                conn.execute("ALTER TABLE clipboard_entries ADD COLUMN pinned INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass  # Column already exists
            try:
                conn.execute("ALTER TABLE command_entries ADD COLUMN pinned INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass

            conn.commit()
        
        # Set restrictive file permissions
        os.chmod(self.db_path, 0o600)
        logger.info(f"Database initialized at {self.db_path}")
    
    def add_text_entry(self, text_content: str) -> Optional[int]:
        """
        Add a text clipboard entry
        
        Args:
            text_content: The text to store
            
        Returns:
            Entry ID if successful, None if duplicate
        """
        content_hash = self._hash_content(text_content)
        content_size = len(text_content.encode('utf-8'))
        
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO clipboard_entries 
                    (content_type, content_hash, content_size, text_content)
                    VALUES (?, ?, ?, ?)
                """, ('text', content_hash, content_size, text_content))
                conn.commit()
                entry_id = cursor.lastrowid
                logger.debug(f"Added text entry with ID {entry_id}")
                return entry_id
        except sqlite3.IntegrityError:
            # Duplicate hash - content already exists
            logger.debug(f"Duplicate text content (hash: {content_hash})")
            return None
        except Exception as e:
            logger.error(f"Error adding text entry: {e}")
            return None
    
    def add_image_entry(self, image_path: str, content_hash: str, 
                       content_size: int) -> Optional[int]:
        """
        Add an image clipboard entry
        
        Args:
            image_path: Relative path to saved image
            content_hash: Hash of image content
            content_size: Size of image in bytes
            
        Returns:
            Entry ID if successful, None if duplicate
        """
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO clipboard_entries 
                    (content_type, content_hash, content_size, image_path)
                    VALUES (?, ?, ?, ?)
                """, ('image', content_hash, content_size, image_path))
                conn.commit()
                entry_id = cursor.lastrowid
                logger.debug(f"Added image entry with ID {entry_id}")
                return entry_id
        except sqlite3.IntegrityError:
            logger.debug(f"Duplicate image content (hash: {content_hash})")
            return None
        except Exception as e:
            logger.error(f"Error adding image entry: {e}")
            return None
    
    def get_recent_entries(self, limit: int = 50, 
                          content_type: Optional[str] = None,
                          pinned: Optional[int] = None,
                          sort_by: str = 'date') -> List[ClipboardEntry]:
        """
        Get recent clipboard entries
        
        Args:
            limit: Maximum number of entries to return
            content_type: Filter by 'text' or 'image' (None = all)
            pinned: Filter by pin status (None = all, 1 = pinned, 0 = unpinned)
            sort_by: Sort order ('date', 'size', 'type')
            
        Returns:
            List of ClipboardEntry objects
        """
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row

                order_map = {
                    'date': 'pinned DESC, timestamp DESC',
                    'size': 'pinned DESC, content_size DESC',
                    'type': 'pinned DESC, content_type ASC, timestamp DESC',
                }
                order_by = order_map.get(sort_by, 'pinned DESC, timestamp DESC')
                
                conditions = []
                params = []

                if content_type:
                    conditions.append("content_type = ?")
                    params.append(content_type)
                if pinned is not None:
                    conditions.append("pinned = ?")
                    params.append(pinned)

                where_clause = (" WHERE " + " AND ".join(conditions)) if conditions else ""
                
                query = f"""
                    SELECT * FROM clipboard_entries{where_clause}
                    ORDER BY {order_by}
                    LIMIT ?
                """
                params.append(limit)
                rows = conn.execute(query, params).fetchall()
                
                entries = []
                for row in rows:
                    entry = ClipboardEntry(
                        id=row['id'],
                        timestamp=datetime.fromisoformat(row['timestamp']),
                        content_type=row['content_type'],
                        content_hash=row['content_hash'],
                        content_size=row['content_size'],
                        text_content=row['text_content'],
                        image_path=row['image_path'],
                        created_at=datetime.fromisoformat(row['created_at']),
                        pinned=row['pinned'] if 'pinned' in row.keys() else 0,
                    )
                    entries.append(entry)
                return entries
        except Exception as e:
            logger.error(f"Error retrieving recent entries: {e}")
            return []
    
    def get_entry_by_hash(self, content_hash: str) -> Optional[ClipboardEntry]:
        """Get a clipboard entry by its content hash"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT * FROM clipboard_entries WHERE content_hash = ?",
                    (content_hash,)
                ).fetchone()
                
                if row:
                    return ClipboardEntry(
                        id=row['id'],
                        timestamp=datetime.fromisoformat(row['timestamp']),
                        content_type=row['content_type'],
                        content_hash=row['content_hash'],
                        content_size=row['content_size'],
                        text_content=row['text_content'],
                        image_path=row['image_path'],
                        created_at=datetime.fromisoformat(row['created_at']),
                        pinned=row['pinned'] if 'pinned' in row.keys() else 0,
                    )
                return None
        except Exception as e:
            logger.error(f"Error retrieving entry by hash: {e}")
            return None
    
    def get_entry_by_id(self, entry_id: int) -> Optional[ClipboardEntry]:
        """Get a clipboard entry by its ID"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT * FROM clipboard_entries WHERE id = ?",
                    (entry_id,)
                ).fetchone()
                
                if row:
                    return ClipboardEntry(
                        id=row['id'],
                        timestamp=datetime.fromisoformat(row['timestamp']),
                        content_type=row['content_type'],
                        content_hash=row['content_hash'],
                        content_size=row['content_size'],
                        text_content=row['text_content'],
                        image_path=row['image_path'],
                        created_at=datetime.fromisoformat(row['created_at']),
                        pinned=row['pinned'] if 'pinned' in row.keys() else 0,
                    )
                return None
        except Exception as e:
            logger.error(f"Error retrieving entry by ID: {e}")
            return None
    
    def get_statistics(self) -> dict:
        """Get database statistics"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                # Total entries
                total = cursor.execute(
                    "SELECT COUNT(*) FROM clipboard_entries"
                ).fetchone()[0]
                
                # Text entries
                text_count = cursor.execute(
                    "SELECT COUNT(*) FROM clipboard_entries WHERE content_type = 'text'"
                ).fetchone()[0]
                
                # Image entries
                image_count = cursor.execute(
                    "SELECT COUNT(*) FROM clipboard_entries WHERE content_type = 'image'"
                ).fetchone()[0]
                
                # Total size
                total_size = cursor.execute(
                    "SELECT COALESCE(SUM(content_size), 0) FROM clipboard_entries"
                ).fetchone()[0]
                
                return {
                    'total_entries': total,
                    'text_entries': text_count,
                    'image_entries': image_count,
                    'total_size_bytes': total_size,
                    'total_size_mb': round(total_size / (1024 * 1024), 2)
                }
        except Exception as e:
            logger.error(f"Error retrieving statistics: {e}")
            return {}
    
    def delete_old_entries(self, keep_count: int = 10000) -> int:
        """
        Delete old entries to maintain database size
        
        Args:
            keep_count: Number of most recent entries to keep
            
        Returns:
            Number of entries deleted
        """
        try:
            with sqlite3.connect(self.db_path) as conn:
                # Get IDs of entries to keep
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id FROM clipboard_entries 
                    ORDER BY timestamp DESC 
                    LIMIT ?
                """, (keep_count,))
                keep_ids = [row[0] for row in cursor.fetchall()]
                
                if not keep_ids:
                    return 0
                
                # Delete entries not in keep list
                placeholders = ','.join('?' * len(keep_ids))
                cursor.execute(f"""
                    DELETE FROM clipboard_entries 
                    WHERE id NOT IN ({placeholders})
                """, keep_ids)
                conn.commit()
                
                deleted_count = cursor.rowcount
                logger.info(f"Deleted {deleted_count} old entries")
                return deleted_count
        except Exception as e:
            logger.error(f"Error deleting old entries: {e}")
            return 0
    
    def delete_by_id(self, entry_id: int) -> bool:
        """Delete a specific entry by ID"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM clipboard_entries WHERE id = ?", (entry_id,))
                conn.commit()
                deleted = cursor.rowcount > 0
                if deleted:
                    logger.info(f"Deleted entry with ID {entry_id}")
                return deleted
        except Exception as e:
            logger.error(f"Error deleting entry by ID: {e}")
            return False
    
    def delete_by_type(self, content_type: str) -> int:
        """Delete all entries of a specific type (text or image)"""
        try:
            if content_type not in ('text', 'image'):
                raise ValueError(f"Invalid content type: {content_type}")
            
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM clipboard_entries WHERE content_type = ?",
                    (content_type,)
                )
                conn.commit()
                deleted_count = cursor.rowcount
                logger.info(f"Deleted {deleted_count} {content_type} entries")
                return deleted_count
        except Exception as e:
            logger.error(f"Error deleting entries by type: {e}")
            return 0
    
    def delete_all(self) -> int:
        """Delete all entries from database"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM clipboard_entries")
                conn.commit()
                deleted_count = cursor.rowcount
                logger.info(f"Deleted all {deleted_count} entries")
                return deleted_count
        except Exception as e:
            logger.error(f"Error deleting all entries: {e}")
            return 0
    
    def delete_before_date(self, before_datetime: datetime) -> int:
        """Delete entries before a specific datetime"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM clipboard_entries WHERE timestamp < ?",
                    (before_datetime.isoformat(),)
                )
                conn.commit()
                deleted_count = cursor.rowcount
                logger.info(f"Deleted {deleted_count} entries before {before_datetime}")
                return deleted_count
        except Exception as e:
            logger.error(f"Error deleting entries before date: {e}")
            return 0
    
    def search_entries(self, query: str, limit: int = 50,
                       content_type: Optional[str] = None,
                       pinned: Optional[int] = None,
                       sort_by: str = 'date') -> List[ClipboardEntry]:
        """Search clipboard entries by text content (LIKE query)"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                pattern = f"%{query}%"

                order_map = {
                    'date': 'pinned DESC, timestamp DESC',
                    'size': 'pinned DESC, content_size DESC',
                    'type': 'pinned DESC, content_type ASC, timestamp DESC',
                }
                order_by = order_map.get(sort_by, 'pinned DESC, timestamp DESC')

                conditions = ["text_content LIKE ?"]
                params = [pattern]

                if content_type:
                    conditions.append("content_type = ?")
                    params.append(content_type)
                if pinned is not None:
                    conditions.append("pinned = ?")
                    params.append(pinned)

                where_clause = " WHERE " + " AND ".join(conditions)
                query_sql = f"""
                    SELECT * FROM clipboard_entries{where_clause}
                    ORDER BY {order_by}
                    LIMIT ?
                """
                params.append(limit)
                rows = conn.execute(query_sql, params).fetchall()
                entries = []
                for row in rows:
                    entry = ClipboardEntry(
                        id=row['id'],
                        timestamp=datetime.fromisoformat(row['timestamp']),
                        content_type=row['content_type'],
                        content_hash=row['content_hash'],
                        content_size=row['content_size'],
                        text_content=row['text_content'],
                        image_path=row['image_path'],
                        created_at=datetime.fromisoformat(row['created_at']),
                        pinned=row['pinned'] if 'pinned' in row.keys() else 0,
                    )
                    entries.append(entry)
                return entries
        except Exception as e:
            logger.error(f"Error searching entries: {e}")
            return []

    def get_entries_for_date(self, date_str: str) -> List[ClipboardEntry]:
        """Get all entries for a specific date (YYYY-MM-DD)"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                query = """
                    SELECT * FROM clipboard_entries 
                    WHERE DATE(timestamp) = ?
                    ORDER BY timestamp DESC
                """
                rows = conn.execute(query, (date_str,)).fetchall()
                
                entries = []
                for row in rows:
                    entry = ClipboardEntry(
                        id=row['id'],
                        timestamp=datetime.fromisoformat(row['timestamp']),
                        content_type=row['content_type'],
                        content_hash=row['content_hash'],
                        content_size=row['content_size'],
                        text_content=row['text_content'],
                        image_path=row['image_path'],
                        created_at=datetime.fromisoformat(row['created_at']),
                        pinned=row['pinned'] if 'pinned' in row.keys() else 0,
                    )
                    entries.append(entry)
                return entries
        except Exception as e:
            logger.error(f"Error retrieving entries for date: {e}")
            return []
    
    # --- Command entry methods ---

    def add_or_merge_command(self, command_text: str, exit_code: int,
                             working_dir: str = "", session_id: str = "") -> Optional[int]:
        """
        Add a command entry or merge if duplicate (same command hash).

        Uses INSERT ... ON CONFLICT to atomically increment run_count
        and update last-run metadata.
        """
        normalized = command_text.strip()
        if not normalized:
            return None

        command_hash = self._hash_content(normalized)

        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO command_entries
                        (command_hash, command_text, exit_code, working_dir, session_id)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(command_hash) DO UPDATE SET
                        run_count = run_count + 1,
                        last_run_at = CURRENT_TIMESTAMP,
                        exit_code = excluded.exit_code,
                        working_dir = excluded.working_dir,
                        session_id = COALESCE(excluded.session_id, command_entries.session_id)
                """, (command_hash, normalized, exit_code, working_dir, session_id or None))
                conn.commit()

                if cursor.rowcount == 0:
                    # Should not happen with upsert, but be safe
                    return None

                # For inserted rows, lastrowid is set; for updated rows, it's the matched id
                if cursor.lastrowid:
                    return cursor.lastrowid

                # If lastrowid is not set (upsert update path on some SQLite versions),
                # fetch by hash
                row = conn.execute(
                    "SELECT id FROM command_entries WHERE command_hash = ?",
                    (command_hash,)
                ).fetchone()
                return row[0] if row else None

        except Exception as e:
            logger.error(f"Error adding/merging command entry: {e}")
            return None

    def get_recent_commands(self, limit: int = 50,
                            sort_by: str = "last_run",
                            pinned: Optional[int] = None) -> List[CommandEntry]:
        """
        Get recent command entries, sorted by last_run_at or run_count.

        Args:
            limit: Maximum entries to return
            sort_by: 'last_run' (default), 'frequency', or 'command'
            pinned: Filter by pin status (None = all, 1 = pinned, 0 = unpinned)
        """
        order_map = {
            'last_run': 'last_run_at DESC',
            'frequency': 'run_count DESC',
            'command': 'command_text ASC',
        }
        order_col = order_map.get(sort_by, 'last_run_at DESC')
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                params = []
                where_clause = ""
                if pinned is not None:
                    where_clause = " WHERE pinned = ?"
                    params.append(pinned)
                params.append(limit)
                rows = conn.execute(f"""
                    SELECT * FROM command_entries{where_clause}
                    ORDER BY pinned DESC, {order_col}
                    LIMIT ?
                """, params).fetchall()

                return [self._row_to_command_entry(r) for r in rows]
        except Exception as e:
            logger.error(f"Error retrieving recent commands: {e}")
            return []

    def get_command_by_hash(self, command_hash: str) -> Optional[CommandEntry]:
        """Get a command entry by its hash"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT * FROM command_entries WHERE command_hash = ?",
                    (command_hash,)
                ).fetchone()
                return self._row_to_command_entry(row) if row else None
        except Exception as e:
            logger.error(f"Error retrieving command by hash: {e}")
            return None

    def get_command_by_id(self, entry_id: int) -> Optional[CommandEntry]:
        """Get a command entry by its ID"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT * FROM command_entries WHERE id = ?",
                    (entry_id,)
                ).fetchone()
                return self._row_to_command_entry(row) if row else None
        except Exception as e:
            logger.error(f"Error retrieving command by ID: {e}")
            return None

    def get_command_statistics(self) -> dict:
        """Get command database statistics"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()

                total = cursor.execute(
                    "SELECT COUNT(*) FROM command_entries"
                ).fetchone()[0]

                total_runs = cursor.execute(
                    "SELECT COALESCE(SUM(run_count), 0) FROM command_entries"
                ).fetchone()[0]

                unique = cursor.execute(
                    "SELECT COUNT(*) FROM command_entries WHERE run_count = 1"
                ).fetchone()[0]

                zero_exit = cursor.execute(
                    "SELECT COUNT(*) FROM command_entries WHERE exit_code = 0"
                ).fetchone()[0]

                return {
                    'total_unique_commands': total,
                    'total_runs': total_runs,
                    'single_run_commands': unique,
                    'zero_exit_commands': zero_exit,
                    'error_commands': total - zero_exit,
                }
        except Exception as e:
            logger.error(f"Error retrieving command statistics: {e}")
            return {}

    def search_commands(self, query: str, limit: int = 50,
                        pinned: Optional[int] = None,
                        sort_by: str = 'last_run') -> List[CommandEntry]:
        """Search commands by text (LIKE query)"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                pattern = f"%{query}%"
                order_map = {
                    'last_run': 'run_count DESC, last_run_at DESC',
                    'frequency': 'run_count DESC',
                    'command': 'command_text ASC',
                }
                order_col = order_map.get(sort_by, 'run_count DESC, last_run_at DESC')
                conditions = ["command_text LIKE ?"]
                params = [pattern]
                if pinned is not None:
                    conditions.append("pinned = ?")
                    params.append(pinned)
                where_clause = " WHERE " + " AND ".join(conditions)
                params.append(limit)
                rows = conn.execute(f"""
                    SELECT * FROM command_entries{where_clause}
                    ORDER BY pinned DESC, {order_col}
                    LIMIT ?
                """, params).fetchall()
                return [self._row_to_command_entry(r) for r in rows]
        except Exception as e:
            logger.error(f"Error searching commands: {e}")
            return []

    def get_commands_for_date(self, date_str: str) -> List[CommandEntry]:
        """Get commands run on a specific date (YYYY-MM-DD)"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute("""
                    SELECT * FROM command_entries
                    WHERE DATE(last_run_at) = ?
                    ORDER BY run_count DESC
                """, (date_str,)).fetchall()
                return [self._row_to_command_entry(r) for r in rows]
        except Exception as e:
            logger.error(f"Error retrieving commands for date: {e}")
            return []

    def delete_command_by_id(self, entry_id: int) -> bool:
        """Delete a specific command entry by ID"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM command_entries WHERE id = ?", (entry_id,))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Error deleting command by ID: {e}")
            return False

    def delete_all_commands(self) -> int:
        """Delete all command entries"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM command_entries")
                conn.commit()
                return cursor.rowcount
        except Exception as e:
            logger.error(f"Error deleting all commands: {e}")
            return 0

    def delete_old_commands(self, keep_count: int = 50000) -> int:
        """Delete oldest command entries beyond keep_count"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id FROM command_entries
                    ORDER BY last_run_at DESC
                    LIMIT ?
                """, (keep_count,))
                keep_ids = [row[0] for row in cursor.fetchall()]

                if not keep_ids:
                    return 0

                placeholders = ','.join('?' * len(keep_ids))
                cursor.execute(f"""
                    DELETE FROM command_entries
                    WHERE id NOT IN ({placeholders})
                """, keep_ids)
                conn.commit()
                return cursor.rowcount
        except Exception as e:
            logger.error(f"Error deleting old commands: {e}")
            return 0

    # --- Pin / Unpin methods ---

    def pin_entry(self, entry_id: int) -> bool:
        """Pin a clipboard entry so it appears at the top"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE clipboard_entries SET pinned = 1 WHERE id = ?",
                    (entry_id,)
                )
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Error pinning entry {entry_id}: {e}")
            return False

    def unpin_entry(self, entry_id: int) -> bool:
        """Unpin a clipboard entry"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE clipboard_entries SET pinned = 0 WHERE id = ?",
                    (entry_id,)
                )
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Error unpinning entry {entry_id}: {e}")
            return False

    def toggle_pin_entry(self, entry_id: int) -> Optional[bool]:
        """Toggle pin state, returns new pinned value or None on error"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT pinned FROM clipboard_entries WHERE id = ?", (entry_id,))
                row = cursor.fetchone()
                if row is None:
                    return None
                new_val = 0 if row[0] else 1
                cursor.execute("UPDATE clipboard_entries SET pinned = ? WHERE id = ?", (new_val, entry_id))
                conn.commit()
                return bool(new_val)
        except Exception as e:
            logger.error(f"Error toggling pin for entry {entry_id}: {e}")
            return None

    def pin_command(self, entry_id: int) -> bool:
        """Pin a command entry so it appears at the top"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE command_entries SET pinned = 1 WHERE id = ?",
                    (entry_id,)
                )
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Error pinning command {entry_id}: {e}")
            return False

    def unpin_command(self, entry_id: int) -> bool:
        """Unpin a command entry"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE command_entries SET pinned = 0 WHERE id = ?",
                    (entry_id,)
                )
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Error unpinning command {entry_id}: {e}")
            return False

    def toggle_pin_command(self, entry_id: int) -> Optional[bool]:
        """Toggle pin state for a command, returns new pinned value or None on error"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT pinned FROM command_entries WHERE id = ?", (entry_id,))
                row = cursor.fetchone()
                if row is None:
                    return None
                new_val = 0 if row[0] else 1
                cursor.execute("UPDATE command_entries SET pinned = ? WHERE id = ?", (new_val, entry_id))
                conn.commit()
                return bool(new_val)
        except Exception as e:
            logger.error(f"Error toggling pin for command {entry_id}: {e}")
            return None

    @staticmethod
    def _hash_content(content: str) -> str:
        """Generate SHA256 hash of content"""
        return hashlib.sha256(content.encode('utf-8')).hexdigest()

    @staticmethod
    def _row_to_command_entry(row) -> Optional[CommandEntry]:
        """Convert a sqlite3.Row to a CommandEntry dataclass"""
        if not row:
            return None
        return CommandEntry(
            id=row['id'],
            first_run_at=datetime.fromisoformat(row['first_run_at']) if row['first_run_at'] else None,
            last_run_at=datetime.fromisoformat(row['last_run_at']) if row['last_run_at'] else None,
            run_count=row['run_count'],
            exit_code=row['exit_code'],
            working_dir=row['working_dir'],
            command_hash=row['command_hash'],
            command_text=row['command_text'],
            session_id=row['session_id'],
            pinned=row['pinned'] if 'pinned' in row.keys() else 0,
        )

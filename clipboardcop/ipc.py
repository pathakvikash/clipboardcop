"""
Inter-process communication (IPC) between CLI and daemon
Uses Unix domain sockets for communication
"""

import json
import logging
import socket
import os
from pathlib import Path
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)


class DaemonClient:
    """Client for communicating with the daemon"""
    
    def __init__(self, socket_path: Path):
        self.socket_path = socket_path
    
    def send_command(self, command: str, data: Optional[Dict[str, Any]] = None,
                     timeout: Optional[float] = None) -> Optional[Dict]:
        """
        Send a command to the daemon

        Args:
            command: Command name ('status', 'stats', etc.)
            data: Optional additional data
            timeout: Optional read timeout (seconds) for slow handlers such as
                the system-audio probe; defaults to 2.0s.

        Returns:
            Response from daemon or None if failed
        """
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(max(3.0, timeout or 0))
            sock.connect(str(self.socket_path))

            payload = {
                'command': command,
                'data': data or {}
            }

            message = json.dumps(payload) + '\n'
            sock.sendall(message.encode())

            # Properly shutdown send side to signal EOF
            sock.shutdown(socket.SHUT_WR)

            response_data = b''
            sock.settimeout(timeout if timeout is not None else 2.0)
            while True:
                try:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    response_data += chunk
                except socket.timeout:
                    break
                except Exception:
                    break
            
            sock.close()
            
            if response_data:
                response = json.loads(response_data.decode())
                return response
            return None
            
        except FileNotFoundError:
            logger.error(f"Daemon socket not found at {self.socket_path}")
            return None
        except ConnectionRefusedError:
            logger.error("Connection refused - daemon may not be running")
            return None
        except Exception as e:
            logger.error(f"Error communicating with daemon: {e}")
            return None


class DaemonServer:
    """Server for receiving IPC commands from CLI"""
    
    def __init__(self, socket_path: Path):
        self.socket_path = socket_path
        self.handlers = {}
    
    def register_handler(self, command: str, handler):
        """Register a command handler"""
        self.handlers[command] = handler
    
    def start(self, backlog: int = 5) -> socket.socket:
        """
        Start the IPC server
        
        Args:
            backlog: Maximum queued connections
            
        Returns:
            The server socket
        """
        # Remove existing socket if present
        if self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except Exception as e:
                logger.warning(f"Could not remove old socket: {e}")
        
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(self.socket_path))
        sock.listen(backlog)
        
        # Set restrictive permissions
        os.chmod(self.socket_path, 0o600)
        
        logger.info(f"IPC server started on {self.socket_path}")
        return sock
    
    def handle_connection(self, conn: socket.socket, addr) -> None:
        """
        Handle a single client connection
        
        Args:
            conn: Client socket connection
            addr: Client address
        """
        try:
            conn.settimeout(3.0)
            data = b''
            
            # Read until we get a complete message (ends with newline)
            while True:
                try:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                    # Check if we have a complete message (contains newline)
                    if b'\n' in data:
                        break
                except socket.timeout:
                    break
            
            if data:
                try:
                    request = json.loads(data.decode().strip())
                    command = request.get('command')
                    request_data = request.get('data', {})
                    
                    if command in self.handlers:
                        response = self.handlers[command](request_data)
                    else:
                        response = {'error': f'Unknown command: {command}'}
                    
                    response_msg = json.dumps(response) + '\n'
                    conn.sendall(response_msg.encode())
                except json.JSONDecodeError:
                    logger.error("Failed to parse JSON from client")
                    conn.sendall(b'{"error": "Invalid JSON"}\n')
            
            # Properly shutdown socket
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except:
                pass
            conn.close()
        except Exception as e:
            logger.error(f"Error handling connection: {e}")
            try:
                conn.close()
            except:
                pass

#!/usr/bin/env python3

import sys
import socket
from pathlib import Path

def send_daemon_command(command, socket_path=None):
    if socket_path is None:
        socket_path = str(Path.home() / ".local" / "share" / "llama-daemon" / "daemon.sock")
    try:
        client_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client_socket.connect(socket_path)
        client_socket.send(command.encode())
        response = client_socket.recv(1024).decode()
        client_socket.close()
        return response
    except Exception as e:
        print(f"Error: {e}")
        return None

def main():
    if len(sys.argv) != 2:
        print("Usage: llama-client.py [start|stop|status]")
        sys.exit(1)
        
    command = sys.argv[1]
    
    if command not in ["start", "stop", "status"]:
        print("Invalid command. Use: start, stop, or status")
        sys.exit(1)
    
    response = send_daemon_command(command)
    if response:
        print(response)
    else:
        print("Failed to communicate with daemon")
        sys.exit(1)

if __name__ == "__main__":
    main()

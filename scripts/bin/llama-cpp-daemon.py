#!/usr/bin/env python3

import os
import sys
import signal
import subprocess
import threading
import socket
import json
import logging
import time
from pathlib import Path
from datetime import datetime, timedelta

class LlamaCppDaemon:
    def __init__(self, listen_port=8011, forward_port=8012):
        self.listen_port = listen_port
        self.forward_port = forward_port
        self.forward_host = '127.0.0.1'  # The container's port is mapped to the host

        self.container_process = None
        self.container_name = "llama-cpp-server"
        self.last_api_access_time = None
        self.should_stop = False
        self.start_lock = threading.Lock() # Prevents race conditions during startup

        # Command to run the llama-cpp server in a podman container
        self.command = [
            "podman", "run", "--rm", "--name", self.container_name,
            "--device", "nvidia.com/gpu=all",
            "--security-opt=label=disable",
            "-v", "/ssd/llama.cpp/models:/models:z",
            "-p", f"{self.forward_port}:{self.forward_port}",
            "ghcr.io/ggml-org/llama.cpp:server-cuda",
            "--host", "0.0.0.0",
            "-m", "/models/Qwen2.5-Coder-1.5B-Q4_K_M.gguf",
            "--port", str(self.forward_port),
            "-ngl", "99",
            "-fa",
            "-ub", "1024",
            "-b", "1024",
            "--ctx-size", "0",
            "--cache-reuse", "256"
        ]
        
        self.setup_logging()
        
    def setup_logging(self):
        log_dir = Path.home() / ".local" / "share" / "llama-daemon"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "daemon.log"
        
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler(log_file),
                logging.StreamHandler()
            ]
        )
        self.logger = logging.getLogger('LlamaProxyDaemon')
        
    def is_on_battery(self):
        try:
            power_supply_path = Path("/sys/class/power_supply")
            if not power_supply_path.exists():
                return False
                
            for adapter in power_supply_path.glob("A*"):
                online_file = adapter / "online"
                if online_file.exists() and online_file.read_text().strip() == "1":
                    return False
            return True
        except Exception as e:
            self.logger.error(f"Error checking power status: {e}")
            return False
            
    def is_container_running(self):
        try:
            result = subprocess.run(
                ["podman", "ps", "--format", "json", "--filter", f"name={self.container_name}"],
                capture_output=True, text=True, check=True
            )
            return len(json.loads(result.stdout)) > 0
        except Exception:
            return False
            
    def check_container_timeout(self):
        # Stop the container if it's been idle for 5 minutes
        if (self.is_container_running() and self.last_api_access_time and
            datetime.now() - self.last_api_access_time > timedelta(minutes=5)):
            self.logger.info("Container idle for over 5 minutes, stopping.")
            self.stop_container()

    def start_container(self):
        if self.is_on_battery():
            self.logger.info("On battery power, not starting container.")
            return False
            
        if self.is_container_running():
            self.logger.info("Container is already running.")
            return True
            
        try:
            self.logger.info("Starting llama-cpp container...")
            # Let container logs go to the daemon's stdout/stderr for simplicity
            self.container_process = subprocess.Popen(self.command, stdout=sys.stdout, stderr=sys.stderr)
            self.logger.info(f"Container process started with PID {self.container_process.pid}")
            return True
        except Exception as e:
            self.logger.error(f"Failed to start container: {e}")
            return False

    def is_server_ready(self, timeout=60):
        """Checks if the backend server is ready to accept connections."""
        self.logger.info(f"Waiting for llama-cpp server on {self.forward_host}:{self.forward_port}...")
        start_time = time.time()
        while time.time() - start_time < timeout:
            try:
                with socket.create_connection((self.forward_host, self.forward_port), timeout=1):
                    self.logger.info("llama-cpp server is ready.")
                    return True
            except (socket.timeout, ConnectionRefusedError):
                time.sleep(1)
        self.logger.error(f"Timeout: llama-cpp server did not become ready within {timeout} seconds.")
        return False

    def stop_container(self):
        self.logger.info(f"Stopping container '{self.container_name}'...")
        try:
            # Use the most reliable way to stop the container
            subprocess.run(["podman", "stop", self.container_name], capture_output=True, timeout=15)
            
            if self.container_process and self.container_process.poll() is None:
                self.container_process.terminate()
                try:
                    self.container_process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.logger.warning("Container process did not terminate gracefully, killing.")
                    self.container_process.kill()
            
            self.container_process = None
            self.last_api_access_time = None
            self.logger.info("Container stopped.")
        except Exception as e:
            self.logger.error(f"Error stopping container: {e}")

    @staticmethod
    def forward_data(src_sock, dest_sock):
        """Reads data from a source socket and writes it to a destination socket."""
        try:
            while True:
                data = src_sock.recv(4096)
                if not data:
                    break
                dest_sock.sendall(data)
        except (OSError, BrokenPipeError):
            pass  # Connection closed by one of the parties
        finally:
            try:
                # Signal the other end that we are done sending data
                dest_sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def handle_forwarding(self, client_socket):
        """
        Handles an incoming connection by forwarding it to the llama-cpp server,
        starting the server first if necessary.
        """
        backend_socket = None
        try:
            # Use a lock to ensure only one thread tries to start the container
            with self.start_lock:
                if not self.is_container_running():
                    self.logger.info("Request received but container is down. Starting it now.")
                    if not self.start_container() or not self.is_server_ready():
                        self.logger.error("Failed to start or initialize container. Aborting request.")
                        if self.is_container_running(): self.stop_container() # Cleanup
                        return

            self.last_api_access_time = datetime.now()
            self.logger.info(f"Forwarding request from {client_socket.getpeername()}...")

            backend_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            backend_socket.connect((self.forward_host, self.forward_port))
            
            # Create two threads for bi-directional data transfer
            client_to_backend = threading.Thread(target=self.forward_data, args=(client_socket, backend_socket))
            backend_to_client = threading.Thread(target=self.forward_data, args=(backend_socket, client_socket))
            
            client_to_backend.start()
            backend_to_client.start()

            client_to_backend.join()
            backend_to_client.join()

        except Exception as e:
            self.logger.error(f"Error during request forwarding: {e}")
        finally:
            if backend_socket:
                backend_socket.close()
            client_socket.close()
            self.logger.debug("Forwarding connection closed.")

    def run_daemon(self):
        server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server_socket.bind(('0.0.0.0', self.listen_port))
        server_socket.listen(10)
        self.logger.info(f"Daemon proxy listening on 0.0.0.0:{self.listen_port}, forwarding to {self.forward_host}:{self.forward_port}")

        def signal_handler(signum, frame):
            self.logger.info("Shutdown signal received, closing down.")
            self.should_stop = True
            self.stop_container()
            server_socket.close()
            sys.exit(0)
            
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
        
        last_timeout_check = datetime.now()
        
        try:
            while not self.should_stop:
                server_socket.settimeout(30)
                try:
                    client_socket, addr = server_socket.accept()
                    self.logger.info(f"Accepted connection from {addr}")
                    thread = threading.Thread(target=self.handle_forwarding, args=(client_socket,), daemon=True)
                    thread.start()
                except socket.timeout:
                    pass # This is expected, gives us a chance to check for shutdown/timeout

                if datetime.now() - last_timeout_check > timedelta(seconds=60):
                    self.check_container_timeout()
                    last_timeout_check = datetime.now()
        except Exception as e:
            self.logger.error(f"Daemon main loop error: {e}")
        finally:
            self.logger.info("Daemon is shutting down.")
            server_socket.close()

def main():
    # The script now runs directly as the daemon.
    # To run in the background, use standard shell tools like 'nohup' or a systemd service.
    # Example: nohup ./your_script_name.py &
    daemon = LlamaCppDaemon(listen_port=8011, forward_port=8012)
    daemon.run_daemon()

if __name__ == "__main__":
    main()

import { io } from "socket.io-client";

// extend window object
declare global {
  interface Window {
    site_name: string;
  }
}

export function initSocket() {
  const siteName = window.site_name || window.location.hostname;
  const url = new URL(`/${siteName}`, window.location.origin);
  if (import.meta.env.DEV) {
    url.port = import.meta.env.VITE_SOCKETIO_PORT || "9000";
  }

  const socket = io(url.toString(), {
    withCredentials: true,
    reconnectionAttempts: 5,
  });

  return socket;
}

export const socket = initSocket();

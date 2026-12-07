/**
 * ANALYTIX CLUB - CORE API CLIENT & DATA ADAPTER
 * Handles REST requests, JWT bearer authorization, toast notifications,
 * intelligent endpoint resolution (Render + Localhost + Offline Cache),
 * and XSS-safe text formatting.
 */

const API = {
  // Primary live backend URL on Render
  RENDER_BACKEND: 'https://analytix-web-238f.onrender.com',

  // Dynamic BASE_URL resolution:
  // If served directly from Render or a custom domain that hosts the API, use window.location.origin.
  // If served on localhost:8000, use localhost:8000.
  // Otherwise default to the live Render backend so all auth/data work out-of-the-box!
  get BASE_URL() {
    if (typeof window === 'undefined') return 'http://127.0.0.1:8000';
    const origin = window.location.origin;
    if (origin.includes('localhost') || origin.includes('127.0.0.1') || origin.includes(':8000')) {
      return origin.startsWith('http') ? origin : 'http://127.0.0.1:8000';
    }
    if (origin.includes('onrender.com') || (origin.startsWith('http') && !origin.includes('file:'))) {
      return origin;
    }
    return this.RENDER_BACKEND;
  },

  TOKEN_KEY: 'analytix_token',
  USER_KEY: 'analytix_user',

  getToken() {
    try {
      return localStorage.getItem(this.TOKEN_KEY);
    } catch (e) {
      return null;
    }
  },

  setToken(token) {
    try {
      if (token) {
        localStorage.setItem(this.TOKEN_KEY, token);
      } else {
        localStorage.removeItem(this.TOKEN_KEY);
      }
    } catch (e) { }
  },

  getUser() {
    try {
      const raw = localStorage.getItem(this.USER_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (e) {
      return null;
    }
  },

  setUser(user) {
    try {
      if (user) {
        localStorage.setItem(this.USER_KEY, JSON.stringify(user));
      } else {
        localStorage.removeItem(this.USER_KEY);
      }
    } catch (e) { }
  },

  clearAuth() {
    try {
      localStorage.removeItem(this.TOKEN_KEY);
      localStorage.removeItem(this.USER_KEY);
      if (typeof document !== 'undefined') {
        const cta = document.getElementById('join-cta-section');
        if (cta) cta.style.display = '';
      }
    } catch (e) { }
  },

  async request(endpoint, options = {}) {
    const url = endpoint.startsWith('http') ? endpoint : `${this.BASE_URL}${endpoint}`;
    const headers = options.headers || {};

    const token = this.getToken();
    if (token && !headers['Authorization']) {
      headers['Authorization'] = `Bearer ${token}`;
    }

    if (!(options.body instanceof FormData) && !headers['Content-Type']) {
      headers['Content-Type'] = 'application/json';
    }

    const method = (options.method || 'GET').toUpperCase();
    const config = {
      ...options,
      headers,
      ...(method === 'GET' ? { cache: 'no-store' } : {})
    };

    try {
      const response = await fetch(url, config);

      // Handle 401 Unauthorized
      if (response.status === 401) {
        const path = window.location.pathname.toLowerCase();
        if (path.includes('dashboard') || path.includes('profile')) {
          this.clearAuth();
          window.location.href = 'login.html';
          return;
        }
      }

      const isJson = (response.headers.get('content-type') || '').includes('application/json');
      const data = isJson ? await response.json() : await response.text();

      if (!response.ok) {
        let errorDetail = 'An unexpected error occurred';
        if (data && typeof data === 'object') {
          if (Array.isArray(data.detail)) {
            errorDetail = data.detail.map(d => d.msg || JSON.stringify(d)).join(', ');
          } else if (data.detail) {
            errorDetail = data.detail;
          } else if (data.message) {
            errorDetail = data.message;
          }
        } else if (typeof data === 'string' && data.trim()) {
          errorDetail = data;
        }
        throw new Error(errorDetail);
      }

      return data;
    } catch (error) {
      console.warn(`API Error [${options.method || 'GET'} ${endpoint}]:`, error);

      // Fallback cache for GET endpoints if backend is cold-starting or offline
      if ((!options.method || options.method === 'GET') && window.OFFLINE_SNAPSHOT && window.OFFLINE_SNAPSHOT[endpoint]) {
        console.info(`Using cached snapshot for ${endpoint}`);
        return window.OFFLINE_SNAPSHOT[endpoint];
      }

      throw error;
    }
  },

  escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  },

  sanitizeUrl(url) {
    if (!url || typeof url !== 'string') return '';
    const clean = url.trim();
    if (/^data:image\/(png|jpe?g|webp|gif);base64,[a-zA-Z0-9+/=]+$/.test(clean)) {
      return clean;
    }
    if (clean.startsWith('http://') || clean.startsWith('https://') || clean.startsWith('/') || clean.startsWith('./') || clean.startsWith('assets/')) {
      return this.escapeHtml(clean);
    }
    return '';
  },

  async compressImageFile(file, maxDim = 360, quality = 0.82) {
    if (!file || !file.type || !file.type.startsWith('image/') || file.type === 'image/gif') {
      return file;
    }
    return new Promise((resolve) => {
      const reader = new FileReader();
      reader.onerror = () => resolve(file);
      reader.onload = () => {
        const img = new Image();
        img.onerror = () => resolve(file);
        img.onload = () => {
          try {
            let { width, height } = img;
            if (width > maxDim || height > maxDim) {
              if (width >= height) {
                height = Math.round((height * maxDim) / width);
                width = maxDim;
              } else {
                width = Math.round((width * maxDim) / height);
                height = maxDim;
              }
            }
            const canvas = document.createElement('canvas');
            canvas.width = width;
            canvas.height = height;
            const ctx = canvas.getContext('2d');
            if (!ctx) return resolve(file);
            ctx.drawImage(img, 0, 0, width, height);
            canvas.toBlob((blob) => {
              if (!blob) return resolve(file);
              const outName = (file.name || 'avatar').replace(/\.[^.]+$/, '') + '.jpg';
              resolve(new File([blob], outName, { type: 'image/jpeg' }));
            }, 'image/jpeg', quality);
          } catch (e) {
            resolve(file);
          }
        };
        img.src = reader.result;
      };
      reader.readAsDataURL(file);
    });
  },

  get(endpoint) {
    return this.request(endpoint, { method: 'GET' });
  },

  post(endpoint, data) {
    return this.request(endpoint, {
      method: 'POST',
      body: JSON.stringify(data)
    });
  },

  put(endpoint, data) {
    return this.request(endpoint, {
      method: 'PUT',
      body: JSON.stringify(data)
    });
  },

  patch(endpoint, data) {
    return this.request(endpoint, {
      method: 'PATCH',
      body: JSON.stringify(data)
    });
  },

  delete(endpoint) {
    return this.request(endpoint, { method: 'DELETE' });
  },

  upload(endpoint, formData) {
    return this.request(endpoint, {
      method: 'POST',
      body: formData
    });
  },

  toast(message, type = 'info') {
    let container = document.querySelector('.toast-container');
    if (!container) {
      container = document.createElement('div');
      container.className = 'toast-container';
      document.body.appendChild(container);
    }

    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    const cleanMsg = this.escapeHtml(message);
    const icon = type === 'success' ? '✓' : type === 'error' ? '✕' : 'ℹ';
    toast.innerHTML = `
      <span style="font-weight: 800; color: ${type === 'error' ? '#F87171' : 'var(--accent-secondary)'}">${icon}</span>
      <span class="toast-message">${cleanMsg}</span>
    `;
    container.appendChild(toast);

    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(12px) scale(0.95)';
      setTimeout(() => toast.remove(), 300);
    }, 4000);
  },

  formatDate(dateStr) {
    if (!dateStr) return 'TBA';
    try {
      const d = new Date(dateStr);
      if (isNaN(d.getTime())) return String(dateStr);
      return d.toLocaleDateString('en-US', {
        month: 'short',
        day: 'numeric',
        year: 'numeric'
      });
    } catch (e) {
      return dateStr || 'TBA';
    }
  },

  formatDateTime(dateStr) {
    if (!dateStr) return 'TBA';
    try {
      const d = new Date(dateStr);
      if (isNaN(d.getTime())) return String(dateStr);
      return d.toLocaleString('en-US', {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
      });
    } catch (e) {
      return dateStr || 'TBA';
    }
  },

  isEventActiveForFrontPage(ev) {
    if (!ev || ev.status !== 'published') return false;
    if (!ev.event_date) return true;
    const d = new Date(ev.event_date);
    if (isNaN(d.getTime())) return true;
    const eventEnd = new Date(d.getFullYear(), d.getMonth(), d.getDate(), 23, 59, 59, 999);
    return Date.now() <= eventEnd.getTime();
  }
};

// Verified Empty Fallback Snapshot (Ensures clean state without stale mock entries)
window.OFFLINE_SNAPSHOT = {
  "/api/stats": {
    "members_count": 1,
    "events_count": 0,
    "hackathons_count": 0,
    "teams_count": 3
  },
  "/api/events": [],
  "/api/hackathons": [],
  "/api/announcements": [],
  "/api/members/teams": {
    "tech": [],
    "design": [],
    "moc": []
  },
  "/api/members/leaderboard": []
};

window.API = API;

/**
 * ANALYTIX CLUB - MEMBER DASHBOARD SCRIPT
 * Manages member view: dashboard metrics, upcoming events,
 * my registrations, club hackathons, announcements, and leaderboard.
 * Hardened with XSS protection and image fallbacks.
 */

let currentMember = null;
let activeMemberTab = 'overview';
let lastMemberSyncAt = 0;

async function refreshActiveMemberTab(force = false) {
  const now = Date.now();
  if (!force && now - lastMemberSyncAt < 4000) return;
  lastMemberSyncAt = now;

  try {
    const freshUser = await API.get('/api/auth/me');
    if (freshUser) {
      API.setUser(freshUser);
      if (freshUser.role === 'admin') {
        window.location.replace('admin-dashboard.html');
        return;
      }
      currentMember = freshUser;
    }
  } catch (e) { }

  if (activeMemberTab === 'overview') loadMemberDashboard();
  else if (activeMemberTab === 'events') loadMemberEvents();
  else if (activeMemberTab === 'hackathons') loadMemberHackathons();
  else if (activeMemberTab === 'announcements') loadMemberAnnouncements();
  else if (activeMemberTab === 'registrations') loadMyRegistrations();
  else if (activeMemberTab === 'leaderboard') loadMemberLeaderboard();
}

document.addEventListener('DOMContentLoaded', async () => {
  currentMember = await Auth.requireAuth();
  if (!currentMember) return;
  if (currentMember.role === 'admin') {
    window.location.replace('admin-dashboard.html');
    return;
  }

  setupMemberNavigation();
  loadMemberDashboard();
  lastMemberSyncAt = Date.now();

  // Live sync whenever admin updates events, hackathons, announcements, or points
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) refreshActiveMemberTab(true);
  });
  window.addEventListener('focus', () => refreshActiveMemberTab(false));
  setInterval(() => {
    if (!document.hidden && activeMemberTab !== 'profile') {
      refreshActiveMemberTab(true);
    }
  }, 15000);

  // Mobile sidebar toggle
  const toggleBtn = document.getElementById('sidebar-toggle');
  const sidebar = document.querySelector('.dashboard-sidebar');
  if (toggleBtn && sidebar) {
    toggleBtn.addEventListener('click', () => {
      sidebar.classList.toggle('open');
    });
  }
});

function setupMemberNavigation() {
  const links = document.querySelectorAll('.sidebar-link[data-tab]');
  links.forEach(link => {
    link.addEventListener('click', (e) => {
      e.preventDefault();
      const tabName = link.getAttribute('data-tab');
      switchMemberTab(tabName);
    });
  });
}

function switchMemberTab(tabName) {
  activeMemberTab = tabName;
  lastMemberSyncAt = Date.now();
  document.querySelectorAll('.sidebar-link').forEach(l => l.classList.remove('active'));
  const activeLink = document.querySelector(`.sidebar-link[data-tab="${tabName}"]`);
  if (activeLink) activeLink.classList.add('active');

  document.querySelectorAll('.content-section').forEach(s => s.classList.remove('active'));
  const activeSection = document.getElementById(`section-${tabName}`);
  if (activeSection) activeSection.classList.add('active');

  const titleMap = {
    overview: 'Member Dashboard',
    events: 'Club Events',
    hackathons: 'Hackathons & Competitions',
    announcements: 'Announcements & Notices',
    registrations: 'My Registrations',
    leaderboard: 'Club Leaderboard',
    profile: 'My Profile'
  };
  const topbarTitle = document.getElementById('dashboard-title');
  if (topbarTitle) topbarTitle.textContent = titleMap[tabName] || 'Member Dashboard';

  const sidebar = document.querySelector('.dashboard-sidebar');
  if (sidebar) sidebar.classList.remove('open');

  if (tabName === 'overview') loadMemberDashboard();
  else if (tabName === 'events') loadMemberEvents();
  else if (tabName === 'hackathons') loadMemberHackathons();
  else if (tabName === 'announcements') loadMemberAnnouncements();
  else if (tabName === 'registrations') loadMyRegistrations();
  else if (tabName === 'leaderboard') loadMemberLeaderboard();
  else if (tabName === 'profile') loadMemberProfileForm();
}

/**
 * 1. MEMBER DASHBOARD OVERVIEW
 */
async function loadMemberDashboard() {
  try {
    const data = await API.get('/api/members/overview');

    // Greeting
    const welcomeName = document.getElementById('member-welcome-name');
    if (welcomeName) welcomeName.textContent = data.member.full_name;

    // Stat cards (if present in DOM)
    const pointsEl = document.getElementById('member-points-stat');
    if (pointsEl) pointsEl.textContent = data.total_points;
    const rankEl = document.getElementById('member-rank-stat');
    if (rankEl) rankEl.textContent = `#${data.rank}`;
    const teamEl = document.getElementById('member-team-stat');
    if (teamEl) teamEl.textContent = data.team || 'None';
    const eventsEl = document.getElementById('member-events-stat');
    if (eventsEl) eventsEl.textContent = data.registered_events_count;

    // Upcoming events preview (active until event date ends)
    const eventsContainer = document.getElementById('member-upcoming-events');
    if (eventsContainer) {
      const upcomingEvents = (data.upcoming_events || []).filter(ev => API.isEventActiveForFrontPage(ev));
      if (!upcomingEvents.length) {
        eventsContainer.innerHTML = `<p style="color: var(--muted); padding: 12px 0;">No upcoming club events scheduled right now. Check back soon!</p>`;
      } else {
        eventsContainer.innerHTML = upcomingEvents.map(ev => {
          const cleanTitle = API.escapeHtml(ev.title);
          const cleanVenue = API.escapeHtml(ev.venue);
          const posterUrl = ev.poster_url || 'https://images.unsplash.com/photo-1551288049-bebda4e38f71?w=400';
          const extRegUrl = API.sanitizeUrl(ev.registration_link);

          return `
            <div class="event-card" style="box-shadow: none; border: 1px solid var(--line);">
              <div class="event-poster-wrapper" style="height: 200px;">
                <img src="${posterUrl}" 
                     class="event-poster" 
                     alt="${cleanTitle}"
                     onerror="this.onerror=null;this.src='https://images.unsplash.com/photo-1551288049-bebda4e38f71?w=400';">
              </div>
              <div class="event-content" style="padding: 16px;">
                <div class="event-meta" style="margin-bottom: 6px; font-size: 0.8rem;">
                  <span>📅 ${API.formatDate(ev.event_date)}</span>
                  <span>📍 ${cleanVenue}</span>
                </div>
                <h4 style="font-size: 1.05rem; margin-bottom: 12px; color: #F7F5FF;">${cleanTitle}</h4>
                <div class="event-footer" style="padding-top: 10px;">
                  ${extRegUrl
              ? `<a href="${extRegUrl}" target="_blank" rel="noopener noreferrer" class="btn btn-primary btn-sm">Register Now ↗</a>`
              : (ev.is_registered
                ? `<span class="status-pill status-approved">Registered (${API.escapeHtml(ev.my_registration_status || 'approved')})</span>`
                : `<button onclick="registerForEvent('${ev.id}')" class="btn btn-primary btn-sm">Register</button>`
              )
            }
                </div>
              </div>
            </div>
          `;
        }).join('');
      }
    }

    // Latest Announcements preview
    const noticesContainer = document.getElementById('member-latest-notices');
    if (noticesContainer) {
      const latestNotices = (data.latest_announcements || []).filter(a => a.status !== 'draft');
      if (!latestNotices.length) {
        noticesContainer.innerHTML = `<p style="color: var(--muted); padding: 12px 0;">No new notices.</p>`;
      } else {
        noticesContainer.innerHTML = latestNotices.map(a => `
          <div class="announcement-card" style="padding: 16px; margin-bottom: 12px; box-shadow: none;">
            <div class="announcement-icon" style="width: 38px; height: 38px; font-size: 1.1rem;">📢</div>
            <div class="announcement-body">
              <div class="announcement-header">
                <strong style="font-size: 0.98rem; color: #F7F5FF;">${API.escapeHtml(a.title)}</strong>
                <span class="announcement-time">${API.formatDate(a.created_at)}</span>
              </div>
              <p style="font-size: 0.88rem; color: var(--text-secondary); margin-top: 4px;">${API.escapeHtml(a.description)}</p>
            </div>
          </div>
        `).join('');
      }
    }

  } catch (err) {
    API.toast('Failed to load member dashboard', 'error');
  }
}

/**
 * 2. EVENTS
 */
async function loadMemberEvents() {
  const container = document.getElementById('member-events-grid');
  if (!container) return;
  container.innerHTML = `<p class="text-center" style="grid-column: 1/-1; padding: 30px;">Loading events...</p>`;

  try {
    const allEvents = await API.get('/api/events');
    const rawEvents = (allEvents || []).filter(ev => ev.status !== 'draft');
    if (!rawEvents.length) {
      container.innerHTML = `<p class="text-center" style="grid-column: 1/-1; padding: 30px; color: var(--muted);">No events published at the moment.</p>`;
      return;
    }

    const events = [...rawEvents].sort((a, b) => {
      const aLive = API.isEventActiveForFrontPage(a) ? 0 : 1;
      const bLive = API.isEventActiveForFrontPage(b) ? 0 : 1;
      return aLive - bLive;
    });

    container.innerHTML = events.map(ev => {
      const cleanTitle = API.escapeHtml(ev.title);
      const cleanDesc = API.escapeHtml(ev.description);
      const cleanVenue = API.escapeHtml(ev.venue);
      const cleanInstructions = API.escapeHtml(ev.instructions || '');
      const posterUrl = ev.poster_url || 'https://images.unsplash.com/photo-1551288049-bebda4e38f71?w=600';
      const extRegUrl = API.sanitizeUrl(ev.registration_link);
      const isLive = API.isEventActiveForFrontPage(ev);

      return `
        <div class="event-card" style="${isLive ? '' : 'opacity: 0.78;'}">
          <div class="event-poster-wrapper">
            <img src="${posterUrl}" 
                 class="event-poster" 
                 alt="${cleanTitle}"
                 onerror="this.onerror=null;this.src='https://images.unsplash.com/photo-1551288049-bebda4e38f71?w=600';">
            <span class="event-badge badge-published">${isLive ? API.escapeHtml(ev.status) : 'Concluded'}</span>
          </div>
          <div class="event-content">
            <div class="event-meta">
              <span>📅 ${API.formatDate(ev.event_date)}</span>
              <span>📍 ${cleanVenue}</span>
            </div>
            <h3 class="event-title">${cleanTitle}</h3>
            <p class="event-desc">${cleanDesc}</p>
            ${cleanInstructions ? `<div style="background: var(--surface-raised); border: 1px dashed var(--line-strong); padding: 8px 12px; border-radius: 8px; font-size: 0.82rem; margin-bottom: 16px; color: var(--text-secondary);"><strong>Details:</strong> ${cleanInstructions}</div>` : ''}
            <div class="event-footer">
              <span style="font-size: 0.82rem; color: var(--muted);">${isLive ? `Deadline: ${API.formatDate(ev.registration_deadline)}` : 'Event Concluded · Archived'}</span>
              ${!isLive
          ? (ev.is_registered
            ? `<span class="status-pill status-${ev.my_registration_status || 'approved'}">Registered</span>`
            : `<span class="status-pill">Completed</span>`)
          : (extRegUrl
            ? `<a href="${extRegUrl}" target="_blank" rel="noopener noreferrer" class="btn btn-primary btn-sm">Register Now ↗</a>`
            : (ev.is_registered
              ? `<span class="status-pill status-${ev.my_registration_status || 'approved'}">Registered (${API.escapeHtml(ev.my_registration_status || 'approved')})</span>`
              : `<button onclick="registerForEvent('${ev.id}')" class="btn btn-primary btn-sm">Register Now</button>`
            )
          )
        }
            </div>
          </div>
        </div>
      `;
    }).join('');
  } catch (err) {
    container.innerHTML = `<p style="color: #fda4af; text-align: center; grid-column: 1/-1;">Failed to load events: ${API.escapeHtml(err.message)}</p>`;
  }
}

async function registerForEvent(eventId) {
  try {
    await API.post(`/api/registrations/events/${eventId}`, {});
    API.toast('Successfully registered for event!', 'success');
    loadMemberEvents();
    loadMemberDashboard();
  } catch (err) {
    API.toast(err.message || 'Registration failed', 'warning');
  }
}

/**
 * 3. HACKATHONS
 */
async function loadMemberHackathons() {
  const container = document.getElementById('member-hackathons-grid');
  if (!container) return;
  container.innerHTML = `<p class="text-center" style="grid-column: 1/-1; padding: 30px;">Loading hackathons...</p>`;

  try {
    const allHackathons = await API.get('/api/hackathons');
    const hackathons = (allHackathons || []).filter(h => h.status !== 'draft');
    if (!hackathons.length) {
      container.innerHTML = `<p class="text-center" style="grid-column: 1/-1; padding: 30px; color: var(--muted);">No hackathons listed at this moment.</p>`;
      return;
    }

    container.innerHTML = hackathons.map(h => {
      const cleanTitle = API.escapeHtml(h.title);
      const cleanOrg = API.escapeHtml(h.organizer);
      const cleanDesc = API.escapeHtml(h.description);
      const cleanLoc = API.escapeHtml(h.location);
      const cleanElig = API.escapeHtml(h.eligibility);
      const cleanSkills = API.escapeHtml(h.required_skills || '');
      const posterUrl = h.poster_url || 'https://images.unsplash.com/photo-1504384308090-c894fdcc538d?w=600';

      return `
        <div class="event-card">
          <div class="event-poster-wrapper">
            <img src="${posterUrl}" 
                 class="event-poster" 
                 alt="${cleanTitle}"
                 onerror="this.onerror=null;this.src='https://images.unsplash.com/photo-1504384308090-c894fdcc538d?w=600';">
            <span class="event-badge badge-${API.escapeHtml(h.mode)}">${API.escapeHtml(h.mode)}</span>
          </div>
          <div class="event-content">
            <div class="event-meta">
              <span>📅 Starts: ${API.formatDate(h.start_date)}</span>
              <span>📍 ${cleanLoc}</span>
            </div>
            <h3 class="event-title">${cleanTitle}</h3>
            <div style="font-size: 0.85rem; font-weight: 600; color: var(--accent-secondary); margin-bottom: 8px;">Organized by ${cleanOrg}</div>
            <p class="event-desc">${cleanDesc}</p>
            
            <div style="margin-bottom: 16px; font-size: 0.82rem; color: var(--text-secondary);">
              <div><strong>Eligibility:</strong> ${cleanElig}</div>
              ${cleanSkills ? `<div><strong>Skills:</strong> ${cleanSkills}</div>` : ''}
            </div>

            <div class="event-footer">
              <span style="font-size: 0.82rem; color: var(--muted);">Deadline: ${API.formatDate(h.deadline)}</span>
              <div style="display: flex; gap: 8px;">
                ${h.registration_link ? `<a href="${encodeURI(h.registration_link)}" target="_blank" rel="noopener noreferrer" class="btn btn-secondary btn-sm">External Link ↗</a>` : ''}
                ${h.is_registered
          ? `<span class="status-pill status-approved">Applied</span>`
          : `<button onclick="applyForHackathon('${h.id}')" class="btn btn-primary btn-sm">Apply Club Team</button>`
        }
              </div>
            </div>
          </div>
        </div>
      `;
    }).join('');
  } catch (err) {
    container.innerHTML = `<p style="color: #fda4af; text-align: center; grid-column: 1/-1;">Failed to load hackathons: ${API.escapeHtml(err.message)}</p>`;
  }
}

async function applyForHackathon(hackathonId) {
  const teamName = prompt('Enter your team name (or leave blank for individual):', 'Analytix Innovators');
  if (teamName === null) return;

  try {
    await API.post(`/api/registrations/hackathons/${hackathonId}`, { team_name: teamName });
    API.toast('Hackathon application submitted!', 'success');
    loadMemberHackathons();
  } catch (err) {
    API.toast(err.message || 'Application failed', 'warning');
  }
}

/**
 * 4. ANNOUNCEMENTS
 */
async function loadMemberAnnouncements() {
  const container = document.getElementById('member-announcements-list');
  if (!container) return;
  container.innerHTML = `<p class="text-center" style="padding: 24px;">Loading announcements...</p>`;

  try {
    const allNotices = await API.get('/api/announcements');
    const list = (allNotices || []).filter(a => a.status !== 'draft');
    if (!list.length) {
      container.innerHTML = `<p class="text-center" style="padding: 24px; color: var(--muted);">No announcements posted.</p>`;
      return;
    }

    container.innerHTML = list.map(a => `
      <div class="announcement-card" style="margin-bottom: 16px;">
        <div class="announcement-icon">📢</div>
        <div class="announcement-body">
          <div class="announcement-header">
            <div>
              <strong style="font-size: 1.15rem;">${API.escapeHtml(a.title)}</strong>
              <span class="skill-pill" style="margin-left: 10px;">${API.escapeHtml(a.category || 'General')}</span>
            </div>
            <span class="announcement-time">${API.formatDate(a.created_at)}</span>
          </div>
          <p class="announcement-desc" style="margin-top: 8px;">${API.escapeHtml(a.description)}</p>
          ${a.image_url ? `<img src="${a.image_url}" style="max-width: 320px; border-radius: 8px; margin-top: 12px; width: 100%; object-fit: cover;" alt="${API.escapeHtml(a.title)}" onerror="this.style.display='none'">` : ''}
        </div>
      </div>
    `).join('');
  } catch (err) {
    container.innerHTML = `<p style="color: red; text-align: center;">Failed to load announcements: ${API.escapeHtml(err.message)}</p>`;
  }
}

/**
 * 5. MY REGISTRATIONS
 */
async function loadMyRegistrations() {
  const eventTable = document.getElementById('my-events-table-body');
  const hackTable = document.getElementById('my-hackathons-table-body');

  if (eventTable) eventTable.innerHTML = `<tr><td colspan="4" class="text-center">Loading registrations...</td></tr>`;
  if (hackTable) hackTable.innerHTML = `<tr><td colspan="4" class="text-center">Loading hackathons...</td></tr>`;

  try {
    const data = await API.get('/api/registrations/my');
    const eventRegs = Array.isArray(data) ? data : (data.events || []);
    const hackRegs = Array.isArray(data) ? [] : (data.hackathons || []);

    // Events
    if (eventTable) {
      if (!eventRegs.length) {
        eventTable.innerHTML = `<tr><td colspan="4" class="text-center" style="padding: 24px;">You haven't registered for any events yet.</td></tr>`;
      } else {
        eventTable.innerHTML = eventRegs.map(r => `
          <tr>
            <td><strong>${API.escapeHtml((r.event && r.event.title) || r.title || 'Event')}</strong></td>
            <td>${API.formatDateTime((r.event && r.event.event_date) || r.event_date)}</td>
            <td>${API.formatDate(r.registered_at || r.created_at)}</td>
            <td><span class="status-pill status-${API.escapeHtml(r.status || 'approved')}">${API.escapeHtml(r.status || 'approved')}</span></td>
          </tr>
        `).join('');
      }
    }

    // Hackathons
    if (hackTable) {
      if (!hackRegs.length) {
        hackTable.innerHTML = `<tr><td colspan="4" class="text-center" style="padding: 24px;">You haven't applied for any hackathons yet.</td></tr>`;
      } else {
        hackTable.innerHTML = hackRegs.map(h => `
          <tr>
            <td><strong>${API.escapeHtml((h.hackathon && h.hackathon.title) || h.title || 'Hackathon')}</strong></td>
            <td>${API.escapeHtml(h.team_name || 'Individual')}</td>
            <td>${API.formatDate(h.registered_at || h.created_at)}</td>
            <td><span class="status-pill status-approved">${API.escapeHtml(h.status || 'approved')}</span></td>
          </tr>
        `).join('');
      }
    }

  } catch (err) {
    API.toast('Failed to load my registrations: ' + err.message, 'error');
  }
}

/**
 * 6. LEADERBOARD
 */
async function loadMemberLeaderboard() {
  const container = document.getElementById('member-leaderboard-body');
  if (!container) return;
  container.innerHTML = `<tr><td colspan="5" class="text-center">Loading leaderboard...</td></tr>`;

  try {
    const leaderboard = await API.get('/api/members/leaderboard');
    if (!leaderboard.length) {
      container.innerHTML = `<tr><td colspan="5" class="text-center" style="padding: 24px;">No members ranked yet.</td></tr>`;
      return;
    }

    container.innerHTML = leaderboard.map(item => {
      const cleanName = API.escapeHtml(item.full_name);
      const cleanTeam = API.escapeHtml(item.team || 'None');
      const cleanInitial = (item.full_name || 'U').charAt(0).toUpperCase();
      const photo = API.sanitizeUrl(item.avatar || item.profile_photo);
      const pts = item.points !== undefined ? item.points : (item.total_points || 0);

      return `
        <tr style="${item.member_id === currentMember.id ? 'background-color: var(--accent-soft);' : ''}">
          <td>
            <strong style="font-size: 1.1rem; color: ${item.rank === 1 ? '#fbbf24' : item.rank === 2 ? '#cbd5e1' : item.rank === 3 ? '#d97706' : '#f8fafc'};">
              #${item.rank}
            </strong>
          </td>
          <td>
            <div style="display: flex; align-items: center; gap: 10px;">
              <div class="user-avatar" style="width: 32px; height: 32px; font-size: 0.8rem;">
                ${photo ? `<img src="${photo}" style="width:100%;height:100%;border-radius:50%;object-fit:cover;" onerror="this.onerror=null;this.parentElement.textContent='${cleanInitial}';">` : cleanInitial}
              </div>
              <div>
                <strong>${cleanName}</strong>
                ${item.member_id === currentMember.id ? `<span class="skill-pill" style="margin-left: 6px;">You</span>` : ''}
              </div>
            </div>
          </td>
          <td><span class="skill-pill">${cleanTeam}</span></td>
          <td><span class="points-pill">⭐ ${pts}</span></td>
          <td>${API.escapeHtml(item.department || 'Analytix Member')}</td>
        </tr>
      `;
    }).join('');
  } catch (err) {
    container.innerHTML = `<tr><td colspan="5" class="text-center" style="color: red;">Failed to load leaderboard: ${API.escapeHtml(err.message)}</td></tr>`;
  }
}

/**
 * 7. MEMBER PROFILE
 */
function loadMemberProfileForm() {
  if (!currentMember) return;
  document.getElementById('member-profile-name').value = currentMember.full_name || '';
  document.getElementById('member-profile-email').value = currentMember.email || '';
  document.getElementById('member-profile-phone').value = currentMember.phone || '';
  document.getElementById('member-profile-dept').value = currentMember.department || '';
  document.getElementById('member-profile-year').value = currentMember.year || '';
  document.getElementById('member-profile-skills').value = currentMember.skills || '';
  document.getElementById('member-profile-bio').value = currentMember.bio || '';
  document.getElementById('member-profile-photo').value = currentMember.profile_photo || '';

  // Read-only badges & Header Strip
  document.getElementById('member-badge-role').textContent = (currentMember.role || 'MEMBER').toUpperCase();
  document.getElementById('member-badge-team').textContent = `TEAM: ${(currentMember.team || 'None').toUpperCase()}`;
  document.getElementById('member-badge-points').textContent = `${currentMember.points || 0} pts`;

  const headerName = document.getElementById('member-header-name');
  if (headerName) headerName.textContent = currentMember.full_name;

  const headerEmail = document.getElementById('member-header-email');
  if (headerEmail) headerEmail.textContent = currentMember.email;

  const avatarCircle = document.getElementById('member-avatar-circle');
  if (avatarCircle) {
    const safeMemberPhoto = API.sanitizeUrl(currentMember.profile_photo);
    if (safeMemberPhoto) {
      avatarCircle.innerHTML = `<img src="${safeMemberPhoto}" alt="Avatar" style="width:100%;height:100%;object-fit:cover;border-radius:inherit;" onerror="this.onerror=null;this.textContent='M';">`;
    } else {
      avatarCircle.textContent = (currentMember.full_name || 'M').charAt(0).toUpperCase();
    }
  }
}

async function handleMemberPhotoUpload(e) {
  const file = e.target.files && e.target.files[0];
  if (!file) return;

  if (!file.type.startsWith('image/')) {
    API.toast('Please select an image file (PNG, JPG, WEBP)', 'error');
    return;
  }

  if (file.size > 10 * 1024 * 1024) {
    API.toast('Image size must be under 10MB', 'error');
    return;
  }

  const statusEl = document.getElementById('member-photo-status');
  if (statusEl) statusEl.textContent = 'Uploading photo...';

  try {
    const uploadFile = typeof API.compressImageFile === 'function' ? await API.compressImageFile(file) : file;
    const formData = new FormData();
    formData.append('file', uploadFile);
    const res = await API.upload('/api/members/upload-photo', formData);
    if (res && res.url) {
      const photoInput = document.getElementById('member-profile-photo');
      if (photoInput) photoInput.value = res.url;

      if (res.user) {
        currentMember = res.user;
        API.setUser(res.user);
        Auth.updateNavbarUser(res.user);
      } else {
        currentMember.profile_photo = res.url;
        API.setUser(currentMember);
        Auth.updateNavbarUser(currentMember);
      }

      loadMemberProfileForm();
      API.toast('Profile photo uploaded and saved!', 'success');
      if (statusEl) statusEl.textContent = 'Photo uploaded successfully ✓';
    }
  } catch (err) {
    API.toast('Upload failed: ' + (err.message || 'Error'), 'error');
    if (statusEl) statusEl.textContent = 'Upload failed. Try again.';
  } finally {
    e.target.value = '';
  }
}

async function handleMemberProfileSubmit(e) {
  e.preventDefault();
  const payload = {
    full_name: document.getElementById('member-profile-name').value.trim(),
    phone: document.getElementById('member-profile-phone').value.trim(),
    department: document.getElementById('member-profile-dept').value.trim(),
    year: document.getElementById('member-profile-year').value.trim(),
    skills: document.getElementById('member-profile-skills').value.trim(),
    bio: document.getElementById('member-profile-bio').value.trim(),
    profile_photo: document.getElementById('member-profile-photo').value.trim()
  };

  try {
    const updated = await API.put('/api/members/me', payload);
    currentMember = updated;
    API.setUser(updated);
    Auth.updateNavbarUser(updated);
    loadMemberProfileForm();
    API.toast('Profile updated successfully!', 'success');
  } catch (err) {
    API.toast('Update failed: ' + err.message, 'error');
  }
}

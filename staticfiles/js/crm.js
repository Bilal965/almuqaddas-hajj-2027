/**
 * Al-Muqaddas CRM — Interactive Frontend Helpers
 */
document.addEventListener('DOMContentLoaded', () => {
  // 1. Mobile Hamburger Sidebar Drawer
  const sidebar = document.getElementById('crmSidebar');
  const backdrop = document.getElementById('crmBackdrop');
  const openBtn = document.getElementById('openSidebarBtn');
  const closeBtn = document.getElementById('closeSidebarBtn');

  function setDrawer(open) {
    if (!sidebar || !backdrop) return;
    sidebar.classList.toggle('open', open);
    backdrop.classList.toggle('show', open);
    document.body.style.overflow = open ? 'hidden' : '';
  }

  if (openBtn) openBtn.addEventListener('click', () => setDrawer(true));
  if (closeBtn) closeBtn.addEventListener('click', () => setDrawer(false));
  if (backdrop) backdrop.addEventListener('click', () => setDrawer(false));

  // 2. Show/Hide Password Toggle (Login & Password Forms)
  document.querySelectorAll('[data-toggle-password]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const targetId = btn.getAttribute('data-toggle-password');
      const input = document.getElementById(targetId);
      if (!input) return;
      const isHidden = input.type === 'password';
      input.type = isHidden ? 'text' : 'password';
      const icon = btn.querySelector('.material-symbols-outlined');
      if (icon) icon.textContent = isHidden ? 'visibility_off' : 'visibility';
    });
  });

  // 3. Debounced Live Search on Dashboard & Haji List
  const filterForm = document.getElementById('hajiFilterForm');
  const resultsContainer = document.getElementById('hajiResultsContainer');
  const searchInput = document.getElementById('hajiSearchInput');
  const resultsCountBadge = document.getElementById('hajiResultsCount');

  if (filterForm && resultsContainer) {
    const ajaxUrl = filterForm.getAttribute('data-ajax-url');
    let debounceTimer = null;

    const runAjaxFilter = () => {
      if (!ajaxUrl) return;
      const params = new URLSearchParams(new FormData(filterForm));
      fetch(`${ajaxUrl}?${params.toString()}`, {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
      })
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (!data) return;
          resultsContainer.innerHTML = data.html;
          if (resultsCountBadge) {
            resultsCountBadge.textContent = `${data.total_count} record(s)`;
          }
        })
        .catch((err) => console.error('Search error:', err));
    };

    if (searchInput) {
      searchInput.addEventListener('input', () => {
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(runAjaxFilter, 260);
      });
    }

    filterForm.querySelectorAll('select, input[type="date"]').forEach((el) => {
      el.addEventListener('change', runAjaxFilter);
    });
  }

  // 4. Package Rate Auto-Fill on Haji Registration / Booking Form
  const pkgSelect = document.getElementById('id_package');
  const pkgRateInput = document.getElementById('id_package_rate');
  const agreementInput = document.getElementById('id_agreement_amount');
  const ratesDataEl = document.getElementById('package-rates-data');

  if (pkgSelect && pkgRateInput && ratesDataEl) {
    let ratesMap = {};
    try {
      ratesMap = JSON.parse(ratesDataEl.textContent || '{}');
    } catch (e) {
      ratesMap = {};
    }
    pkgSelect.addEventListener('change', () => {
      const rate = ratesMap[pkgSelect.value];
      if (rate !== undefined) {
        pkgRateInput.value = rate;
        if (agreementInput && !agreementInput.dataset.userEdited) {
          agreementInput.value = rate;
        }
      }
    });
    if (agreementInput) {
      agreementInput.addEventListener('input', () => {
        agreementInput.dataset.userEdited = '1';
      });
    }
  }

  // 5. Add Payment Form: Auto-populate Haji, Surname, Package, Sharing, Rate & Balance
  const paymentHajiSelect = document.getElementById('id_haji');
  const paymentBookingSelect = document.getElementById('id_booking');
  const bookingInfoEndpoint = document.getElementById('paymentFormRoot')?.getAttribute('data-booking-api');

  if (paymentHajiSelect && paymentBookingSelect && bookingInfoEndpoint) {
    let cachedBookings = [];

    const setFieldText = (id, text) => {
      const el = document.getElementById(id);
      if (el) el.textContent = text || '—';
    };

    const formatINR = (numStr) => {
      const num = parseFloat(numStr || '0');
      return new Intl.NumberFormat('en-IN', {
        style: 'currency',
        currency: 'INR',
        maximumFractionDigits: 2,
      }).format(num);
    };

    const updateBookingPreview = (bookingId) => {
      const b = cachedBookings.find((item) => String(item.id) === String(bookingId));
      if (!b) {
        setFieldText('previewPackage', '—');
        setFieldText('previewSharing', '—');
        setFieldText('previewRate', '—');
        setFieldText('previewAgreed', '—');
        setFieldText('previewPaid', '—');
        setFieldText('previewPending', '—');
        return;
      }
      setFieldText('previewPackage', b.package_name);
      setFieldText('previewSharing', b.room_sharing);
      setFieldText('previewRate', formatINR(b.package_rate));
      setFieldText('previewAgreed', formatINR(b.agreement_amount));
      setFieldText('previewPaid', formatINR(b.total_paid));
      setFieldText('previewPending', formatINR(b.pending_amount));
    };

    const loadHajiInfo = (hajiId, preserveBookingId = null) => {
      if (!hajiId) {
        setFieldText('previewFirstName', '—');
        setFieldText('previewSurname', '—');
        cachedBookings = [];
        paymentBookingSelect.innerHTML = '<option value="">Select a Haji first</option>';
        updateBookingPreview(null);
        return;
      }
      const url = bookingInfoEndpoint.replace('/0/', `/${hajiId}/`);
      fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (!data) return;
          setFieldText('previewFirstName', data.full_name);
          setFieldText('previewSurname', data.surname);
          cachedBookings = data.bookings || [];
          paymentBookingSelect.innerHTML = '';
          if (cachedBookings.length === 0) {
            paymentBookingSelect.innerHTML = '<option value="">No active booking found</option>';
            updateBookingPreview(null);
            return;
          }
          cachedBookings.forEach((b) => {
            const opt = document.createElement('option');
            opt.value = b.id;
            opt.textContent = `${b.package_name} • ${b.room_sharing} (Pending: ${formatINR(b.pending_amount)})`;
            paymentBookingSelect.appendChild(opt);
          });
          if (preserveBookingId && cachedBookings.some((b) => String(b.id) === String(preserveBookingId))) {
            paymentBookingSelect.value = preserveBookingId;
          }
          updateBookingPreview(paymentBookingSelect.value);
        })
        .catch((err) => console.error('Booking lookup error:', err));
    };

    paymentHajiSelect.addEventListener('change', () => loadHajiInfo(paymentHajiSelect.value));
    paymentBookingSelect.addEventListener('change', () => updateBookingPreview(paymentBookingSelect.value));

    if (paymentHajiSelect.value) {
      loadHajiInfo(paymentHajiSelect.value, paymentBookingSelect.value);
    }
  }

  // 6. Dashboard Chart.js Visualizations
  const chartDataEl = document.getElementById('dashboard-chart-data');
  if (chartDataEl && typeof Chart !== 'undefined') {
    try {
      const payload = JSON.parse(chartDataEl.textContent);
      const statusCanvas = document.getElementById('paymentStatusChart');
      if (statusCanvas) {
        new Chart(statusCanvas, {
          type: 'doughnut',
          data: {
            labels: payload.status_labels,
            datasets: [
              {
                data: payload.status_values,
                backgroundColor: ['#15803d', '#d97706', '#dc2626', '#0284c7'],
                borderWidth: 2,
                borderColor: '#ffffff',
              },
            ],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: '66%',
            plugins: {
              legend: {
                position: 'bottom',
                labels: { usePointStyle: true, padding: 14, font: { size: 12 } },
              },
            },
          },
        });
      }

      const monthlyCanvas = document.getElementById('monthlyCollectionChart');
      if (monthlyCanvas) {
        new Chart(monthlyCanvas, {
          type: 'bar',
          data: {
            labels: payload.monthly_labels.length ? payload.monthly_labels : ['No Collections Yet'],
            datasets: [
              {
                label: 'Collection (₹)',
                data: payload.monthly_values.length ? payload.monthly_values : [0],
                backgroundColor: '#0f3d7a',
                borderRadius: 8,
                maxBarThickness: 44,
              },
            ],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: { display: false },
            },
            scales: {
              y: {
                beginAtZero: true,
                ticks: {
                  callback: (val) => '₹' + Number(val).toLocaleString('en-IN'),
                },
                grid: { color: '#e2e8f0' },
              },
              x: {
                grid: { display: false },
              },
            },
          },
        });
      }
    } catch (e) {
      console.error('Chart init error:', e);
    }
  }

  // 7. Agent Contact Auto-Population from Agent Database API
  const agentSelect = document.getElementById('id_agent');
  const agentContactDisplay = document.getElementById('id_agent_contact_display');
  if (agentSelect && agentContactDisplay) {
    const fetchAgentContact = (agentPk) => {
      if (!agentPk) {
        agentContactDisplay.value = '';
        return;
      }
      fetch(`/agents/api/${encodeURIComponent(agentPk)}/`, {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
      })
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (data && data.contact_number) {
            agentContactDisplay.value = data.contact_number;
          } else {
            agentContactDisplay.value = '';
          }
        })
        .catch(() => {
          agentContactDisplay.value = '';
        });
    };

    agentSelect.addEventListener('change', () => fetchAgentContact(agentSelect.value));
    if (agentSelect.value && !agentContactDisplay.value) {
      fetchAgentContact(agentSelect.value);
    }
  }

  // 8. Real-Time Duplicate Check & Normalization Feedback on Haji Registration Form
  const regForm = document.getElementById('hajiRegistrationForm');
  if (regForm) {
    const validateUrl = regForm.dataset.validateUrl;
    const hajiId = regForm.dataset.hajiId || '';
    const csrfInput = regForm.querySelector('input[name="csrfmiddlewaretoken"]');
    const countryInput = document.getElementById('id_country');

    const runFieldUniqueCheck = (inputEl) => {
      const fieldName = inputEl.dataset.uniqueField;
      if (!fieldName || !validateUrl) return;
      const val = (inputEl.value || '').trim();
      const feedbackEl = document.getElementById(`feedback_${inputEl.id}`);
      if (!val) {
        if (feedbackEl) {
          feedbackEl.textContent = '';
          feedbackEl.className = 'md3-unique-feedback small mt-1';
        }
        inputEl.classList.remove('is-invalid', 'is-valid');
        return;
      }

      fetch(validateUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Requested-With': 'XMLHttpRequest',
          'X-CSRFToken': csrfInput ? csrfInput.value : '',
        },
        body: JSON.stringify({
          field: fieldName,
          value: val,
          country: countryInput ? countryInput.value : 'India',
          haji_id: hajiId,
        }),
      })
        .then((res) => res.json())
        .then((data) => {
          if (!feedbackEl) return;
          if (data.valid) {
            inputEl.classList.remove('is-invalid');
            inputEl.classList.add('is-valid');
            feedbackEl.className = 'md3-unique-feedback small mt-1 text-success';
            feedbackEl.textContent = data.message || 'Available';
          } else {
            inputEl.classList.remove('is-valid');
            inputEl.classList.add('is-invalid');
            feedbackEl.className = 'md3-unique-feedback small mt-1 text-danger fw-semibold';
            feedbackEl.textContent = data.message || 'Duplicate value detected.';
          }
        })
        .catch(() => {});
    };

    regForm.querySelectorAll('[data-unique-field]').forEach((inputEl) => {
      inputEl.addEventListener('blur', () => runFieldUniqueCheck(inputEl));
    });
  }
});

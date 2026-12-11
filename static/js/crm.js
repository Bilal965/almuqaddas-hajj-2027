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
      let val = (inputEl.value || '').trim();
      if (fieldName === 'passport_number' && val) {
        val = val.replace(/\s+/g, '').toUpperCase();
        inputEl.value = val;
      }
      const feedbackEl = document.getElementById(`feedback_${inputEl.id}`);
      if (!val) {
        if (feedbackEl) {
          feedbackEl.textContent = '';
          feedbackEl.className = 'md3-unique-feedback small mt-1';
        }
        inputEl.classList.remove('is-invalid', 'is-valid');
        return;
      }

      // Immediate client-side Passport format validation using server-configured rules
      if (fieldName === 'passport_number' && inputEl.dataset.passportRules) {
        try {
          const rules = JSON.parse(inputEl.dataset.passportRules);
          const countryVal = (countryInput ? countryInput.value : 'India').trim().toLowerCase();
          const isIndia = !countryVal || countryVal === 'india' || countryVal === 'in';
          const patterns = isIndia ? (rules.patterns || []) : ['^[A-Z0-9]{6,15}$'];
          const matched = patterns.some((pat) => new RegExp(pat, 'i').test(val));
          if (!matched) {
            inputEl.classList.remove('is-valid');
            inputEl.classList.add('is-invalid');
            if (feedbackEl) {
              feedbackEl.className = 'md3-unique-feedback small mt-1 text-danger fw-semibold';
              feedbackEl.textContent = rules.error_message || 'Invalid Passport number format.';
            }
            return;
          }
        } catch (err) {}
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

  // 9. Document Upload, Asynchronous OCR Extraction, Field Indicators & Draft Saving
  if (regForm && regForm.dataset.ocrUploadUrl) {
    const uploadUrl = regForm.dataset.ocrUploadUrl;
    const draftSaveUrl = regForm.dataset.draftSaveUrl;
    const draftKeyInput = document.getElementById('id_draft_key');
    const verJsonInput = document.getElementById('id_ocr_verification_json');
    const confirmAllCheckbox = document.getElementById('id_confirm_ocr_identity');
    const confirmAllBtn = document.getElementById('confirmAllOcrBtn');
    const saveDraftBtn = document.getElementById('saveDraftBtn');
    const draftFeedback = document.getElementById('draftSaveFeedback');
    const dupBanner = document.getElementById('ocrDuplicateBanner');
    const fullAddrReview = document.getElementById('ocrExtractedAddressReview');
    const fullAddrBox = document.getElementById('ocrFullAddressBox');
    const csrfToken = (regForm.querySelector('input[name="csrfmiddlewaretoken"]') || {}).value || '';
    const hajiIdVal = regForm.dataset.hajiId || '';

    const fieldStates = {};
    try {
      Object.assign(fieldStates, JSON.parse((verJsonInput && verJsonInput.value) || '{}'));
    } catch (e) {}

    const slotDocIds = {};
    const activeDuplicates = {};

    const syncVerificationHidden = () => {
      if (verJsonInput) {
        verJsonInput.value = JSON.stringify(fieldStates);
      }
    };

    const getFieldEl = (fieldName) => document.getElementById(`id_${fieldName}`);

    const renderFieldState = (fieldName) => {
      const el = getFieldEl(fieldName);
      const metaContainer = regForm.querySelector(`[data-ocr-meta="${fieldName}"]`);
      const st = fieldStates[fieldName] || { status: 'GREY' };
      const status = st.status || 'GREY';

      if (el) {
        el.classList.remove('ocr-state-green', 'ocr-state-amber', 'ocr-state-red');
        if (status === 'GREEN') el.classList.add('ocr-state-green');
        else if (status === 'AMBER') el.classList.add('ocr-state-amber');
        else if (status === 'RED') el.classList.add('ocr-state-red');
      }
      if (!metaContainer) return;

      metaContainer.innerHTML = '';
      const pill = document.createElement('span');
      const confPct = st.confidence ? ` ${Math.round(Number(st.confidence) * 100)}%` : '';
      if (status === 'GREEN') {
        pill.className = 'ocr-status-pill ocr-pill-green';
        pill.textContent = st.source ? `Verified${confPct}` : 'Verified';
      } else if (status === 'AMBER') {
        pill.className = 'ocr-status-pill ocr-pill-amber';
        pill.textContent = `OCR Review${confPct}`;
      } else if (status === 'RED') {
        pill.className = 'ocr-status-pill ocr-pill-red';
        pill.textContent = st.reason || 'Check / Duplicate';
      } else {
        pill.className = 'ocr-status-pill ocr-pill-grey';
        pill.textContent = el && el.value ? 'Manual' : 'Empty';
      }
      metaContainer.appendChild(pill);

      if (status === 'AMBER' || status === 'RED' || (el && el.value)) {
        const actions = document.createElement('span');
        actions.className = 'ocr-field-actions ms-1';
        if (status === 'AMBER') {
          const okBtn = document.createElement('button');
          okBtn.type = 'button';
          okBtn.className = 'ocr-mini-btn ocr-mini-btn-confirm';
          okBtn.textContent = '✓ Confirm';
          okBtn.addEventListener('click', () => {
            fieldStates[fieldName] = { ...st, status: 'GREEN' };
            syncVerificationHidden();
            renderFieldState(fieldName);
          });
          actions.appendChild(okBtn);
        }
        const clrBtn = document.createElement('button');
        clrBtn.type = 'button';
        clrBtn.className = 'ocr-mini-btn ocr-mini-btn-clear';
        clrBtn.textContent = '× Clear';
        clrBtn.addEventListener('click', () => {
          if (el) {
            el.value = '';
            delete el.dataset.userEdited;
          }
          delete fieldStates[fieldName];
          syncVerificationHidden();
          renderFieldState(fieldName);
        });
        actions.appendChild(clrBtn);
        metaContainer.appendChild(actions);
      }
    };

    const refreshDuplicateBanner = () => {
      if (!dupBanner) return;
      const entries = Object.entries(activeDuplicates);
      if (!entries.length) {
        dupBanner.classList.add('d-none');
        dupBanner.innerHTML = '';
        return;
      }
      dupBanner.classList.remove('d-none');
      dupBanner.innerHTML = entries
        .map(([fname, info]) => {
          const linkHtml = info.existing_url
            ? ` <a href="${info.existing_url}" target="_blank" class="fw-bold text-decoration-underline">View ${info.existing_serial} (${info.existing_name})</a>`
            : '';
          return `<div><strong>${fname.replace(/_/g, ' ').toUpperCase()}:</strong> ${info.message}${linkHtml}</div>`;
        })
        .join('');
    };

    const setSlotStatusUI = (docType, label, pillClass, errText = '') => {
      const badge = regForm.querySelector(`[data-slot-status="${docType}"]`);
      const errBox = regForm.querySelector(`[data-slot-error="${docType}"]`);
      if (badge) {
        badge.className = `ocr-status-pill ${pillClass}`;
        badge.textContent = label;
      }
      if (errBox) {
        if (errText) {
          errBox.textContent = errText;
          errBox.classList.remove('d-none');
        } else {
          errBox.textContent = '';
          errBox.classList.add('d-none');
        }
      }
    };

    const renderSlotPreview = (docType, fileObj, previewUrl, isPdf) => {
      const box = regForm.querySelector(`[data-slot-preview="${docType}"]`);
      const actions = regForm.querySelector(`[data-slot-actions="${docType}"]`);
      const previewLink = regForm.querySelector(`[data-slot-preview-link="${docType}"]`);
      if (box) {
        box.classList.remove('d-none');
        if (isPdf) {
          box.innerHTML = '<div class="ocr-preview-pdf"><span class="material-symbols-outlined">picture_as_pdf</span></div>';
        } else if (fileObj) {
          const objUrl = URL.createObjectURL(fileObj);
          box.innerHTML = `<img src="${objUrl}" alt="${docType}" class="ocr-preview-thumb">`;
        } else if (previewUrl) {
          box.innerHTML = `<img src="${previewUrl}" alt="${docType}" class="ocr-preview-thumb">`;
        }
      }
      if (actions && previewUrl) {
        actions.classList.remove('d-none');
        if (previewLink) previewLink.href = previewUrl;
      }
    };

    const applyExtractionPayload = (payload) => {
      const docType = payload.document_type;
      slotDocIds[docType] = payload.doc_id;
      const fnLabel = regForm.querySelector(`[data-slot-filename="${docType}"]`);
      if (fnLabel && payload.original_filename) {
        fnLabel.textContent = `${payload.original_filename} (${payload.processing_status_label || payload.ocr_status})`;
      }
      renderSlotPreview(docType, null, payload.preview_url, payload.is_pdf);

      if (payload.ocr_status === 'PENDING' || payload.ocr_status === 'PROCESSING') {
        setSlotStatusUI(docType, 'Processing...', 'ocr-pill-amber');
        return;
      }
      if (payload.ocr_status === 'FAILED') {
        setSlotStatusUI(docType, 'Processing Failed', 'ocr-pill-red', payload.ocr_error || 'OCR could not read text. You can still enter fields manually or Retry OCR.');
        return;
      }

      const ext = payload.extraction || {};
      if (ext.verification_status === 'VERIFIED') {
        setSlotStatusUI(docType, 'Extraction Verified', 'ocr-pill-green');
      } else {
        setSlotStatusUI(docType, 'Needs Review', 'ocr-pill-amber');
      }

      const fields = ext.fields || {};
      const confMeta = ext.confidence_data || {};
      Object.entries(fields).forEach(([fname, val]) => {
        if (val === null || val === undefined || val === '') return;
        const el = getFieldEl(fname);
        const existingState = fieldStates[fname] || {};
        if (!el) return;
        // Preserve already staff-verified or manually edited fields
        if (existingState.status === 'GREEN' || el.dataset.userEdited === '1') return;

        el.value = val;
        const cInfo = confMeta[fname] || {};
        fieldStates[fname] = {
          status: ext.verification_status === 'VERIFIED' ? 'GREEN' : 'AMBER',
          confidence: cInfo.confidence || 0.80,
          source: docType,
          doc_id: payload.doc_id,
        };
        renderFieldState(fname);
        if (el.dataset.uniqueField) {
          el.dispatchEvent(new Event('blur'));
        }
      });

      if (ext.full_extracted_address && fullAddrReview && fullAddrBox) {
        fullAddrReview.classList.remove('d-none');
        fullAddrBox.value = ext.full_extracted_address;
      }

      const dups = payload.duplicate_warnings || {};
      Object.entries(dups).forEach(([fname, info]) => {
        activeDuplicates[fname] = info;
        fieldStates[fname] = { ...(fieldStates[fname] || {}), status: 'RED', reason: 'Duplicate Record' };
        renderFieldState(fname);
      });
      refreshDuplicateBanner();
      syncVerificationHidden();
    };

    const pollOcrStatus = (statusUrl, docType, attempt = 0) => {
      if (attempt > 35) {
        setSlotStatusUI(docType, 'Timeout', 'ocr-pill-red', 'OCR took too long; click Retry OCR or fill manually.');
        return;
      }
      fetch(statusUrl, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
        .then((r) => r.json())
        .then((data) => {
          if (!data || !data.ok) return;
          applyExtractionPayload(data);
          if (data.ocr_status === 'PENDING' || data.ocr_status === 'PROCESSING') {
            setTimeout(() => pollOcrStatus(statusUrl, docType, attempt + 1), 1100);
          }
        })
        .catch(() => {
          setSlotStatusUI(docType, 'Status Error', 'ocr-pill-red', 'Unable to check OCR status. You can enter manually or Retry OCR.');
        });
    };

    // Initialize existing OCR field states & bind change listeners so manual edits stay smooth
    regForm.querySelectorAll('[data-ocr-meta]').forEach((metaEl) => {
      const fname = metaEl.dataset.ocrMeta;
      const el = getFieldEl(fname);
      if (el) {
        el.addEventListener('input', () => {
          el.dataset.userEdited = '1';
          fieldStates[fname] = { status: el.value ? 'GREEN' : 'GREY', manual: true };
          syncVerificationHidden();
          renderFieldState(fname);
        });
        el.addEventListener('change', () => {
          if (el.tagName === 'SELECT' || el.type === 'date') {
            el.dataset.userEdited = '1';
            fieldStates[fname] = { status: el.value ? 'GREEN' : 'GREY', manual: true };
            syncVerificationHidden();
            renderFieldState(fname);
          }
        });
      }
      renderFieldState(fname);
    });

    // Hydrate any pre-existing draft or Haji OCR docs
    const initialDocsEl = document.getElementById('initial-ocr-docs-data');
    if (initialDocsEl) {
      try {
        const docsList = JSON.parse(initialDocsEl.textContent || '[]');
        docsList.forEach((docData) => {
          applyExtractionPayload(docData);
          if (docData.ocr_status === 'PENDING' || docData.ocr_status === 'PROCESSING') {
            pollOcrStatus(docData.status_url, docData.document_type);
          }
        });
      } catch (e) {}
    }

    // Bind upload triggers on all 5 document slots
    regForm.querySelectorAll('.ocr-file-input').forEach((inputEl) => {
      inputEl.addEventListener('change', () => {
        const fileObj = inputEl.files && inputEl.files[0];
        if (!fileObj) return;
        const docType = inputEl.dataset.docType;
        const isPdf = (fileObj.name || '').toLowerCase().endsWith('.pdf');
        renderSlotPreview(docType, isPdf ? null : fileObj, '', isPdf);
        setSlotStatusUI(docType, 'Uploading...', 'ocr-pill-amber');

        const fd = new FormData();
        fd.append('file', fileObj);
        fd.append('document_type', docType);
        if (draftKeyInput && draftKeyInput.value) fd.append('draft_key', draftKeyInput.value);
        if (hajiIdVal) fd.append('haji_id', hajiIdVal);

        fetch(uploadUrl, {
          method: 'POST',
          headers: { 'X-CSRFToken': csrfToken, 'X-Requested-With': 'XMLHttpRequest' },
          body: fd,
        })
          .then((res) => res.json())
          .then((data) => {
            if (!data || !data.ok) {
              setSlotStatusUI(docType, 'Upload Failed', 'ocr-pill-red', (data && data.error) || 'Upload validation failed.');
              return;
            }
            applyExtractionPayload(data);
            if (data.ocr_status === 'PENDING' || data.ocr_status === 'PROCESSING') {
              pollOcrStatus(data.status_url, docType);
            }
          })
          .catch(() => {
            setSlotStatusUI(docType, 'Upload Error', 'ocr-pill-red', 'Network error uploading document.');
          });
      });
    });

    // Retry OCR buttons
    regForm.querySelectorAll('[data-slot-retry]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const docType = btn.dataset.slotRetry;
        const docId = slotDocIds[docType];
        if (!docId) return;
        setSlotStatusUI(docType, 'Retrying OCR...', 'ocr-pill-amber');
        fetch(`/documents/ocr/${docId}/retry/`, {
          method: 'POST',
          headers: { 'X-CSRFToken': csrfToken, 'X-Requested-With': 'XMLHttpRequest' },
        })
          .then((r) => r.json())
          .then((data) => {
            if (data && data.ok) {
              applyExtractionPayload(data);
              if (data.ocr_status === 'PENDING' || data.ocr_status === 'PROCESSING') {
                pollOcrStatus(data.status_url, docType);
              }
            }
          })
          .catch(() => setSlotStatusUI(docType, 'Retry Failed', 'ocr-pill-red', 'Could not retry OCR.'));
      });
    });

    // Confirm all extracted fields
    if (confirmAllBtn) {
      confirmAllBtn.addEventListener('click', () => {
        Object.keys(fieldStates).forEach((fname) => {
          if (fieldStates[fname] && fieldStates[fname].status === 'AMBER') {
            fieldStates[fname].status = 'GREEN';
            renderFieldState(fname);
          }
        });
        syncVerificationHidden();
        if (confirmAllCheckbox) confirmAllCheckbox.checked = true;
      });
    }

    // Save registration draft asynchronously
    if (saveDraftBtn && draftSaveUrl) {
      saveDraftBtn.addEventListener('click', () => {
        const formDataObj = {};
        regForm.querySelectorAll('input, select, textarea').forEach((el) => {
          if (!el.name || el.type === 'file' || el.name === 'csrfmiddlewaretoken' || el.name === 'ocr_verification_json') return;
          if (el.type === 'checkbox') formDataObj[el.name] = el.checked;
          else formDataObj[el.name] = el.value;
        });
        if (draftFeedback) draftFeedback.textContent = 'Saving draft...';
        fetch(draftSaveUrl, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken,
            'X-Requested-With': 'XMLHttpRequest',
          },
          body: JSON.stringify({
            draft_key: draftKeyInput ? draftKeyInput.value : '',
            form_data: formDataObj,
            verification_state: fieldStates,
          }),
        })
          .then((r) => r.json())
          .then((data) => {
            if (data && data.ok) {
              if (draftKeyInput) draftKeyInput.value = data.draft_key;
              if (draftFeedback) draftFeedback.textContent = `Draft saved (${data.updated_at})`;
            } else if (draftFeedback) {
              draftFeedback.textContent = 'Could not save draft.';
            }
          })
          .catch(() => {
            if (draftFeedback) draftFeedback.textContent = 'Error saving draft.';
          });
      });
    }
  }
});

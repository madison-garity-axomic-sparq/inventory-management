<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else>
      <div v-if="successOrder" class="banner banner-success" role="status">
        <span>{{
          t('restocking.successMessage', { orderNumber: successOrder.order_number })
        }}</span>
        <router-link to="/orders" class="banner-link">{{ t('restocking.viewOrders') }}</router-link>
      </div>
      <div v-if="submitError" class="banner banner-error" role="alert">{{ submitError }}</div>

      <div class="card budget-card">
        <div class="budget-header">
          <label for="budget-slider" class="budget-label">{{ t('restocking.budget') }}</label>
          <span class="budget-value">{{ currencySymbol }}{{ budget.toLocaleString() }}</span>
        </div>
        <input
          id="budget-slider"
          v-model.number="budget"
          type="range"
          min="0"
          :max="maxBudget"
          step="100"
          class="budget-slider"
        />
        <div class="budget-hint">{{ t('restocking.budgetHint') }}</div>
      </div>

      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.selectedTotal') }}</div>
          <div class="stat-value">{{ currencySymbol }}{{ selectedTotal.toLocaleString() }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remainingBudget') }}</div>
          <div class="stat-value">{{ currencySymbol }}{{ remainingBudget.toLocaleString() }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.estimatedLeadTime') }}</div>
          <div class="stat-value">
            {{ t('restocking.daysValue', { count: estimatedLeadTime }) }}
          </div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.itemCount') }}</div>
          <div class="stat-value">{{ selectedItems.length }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header card-header-row">
          <h3 class="card-title">{{ t('restocking.candidates') }} ({{ candidates.length }})</h3>
          <button
            type="button"
            class="place-order-btn"
            :disabled="selectedItems.length === 0 || submitting"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.submitting') : t('restocking.placeOrder') }}
          </button>
        </div>
        <div v-if="candidates.length === 0" class="empty-state">
          {{ t('restocking.noCandidates') }}
        </div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th class="col-check">{{ t('restocking.table.select') }}</th>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.name') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th>{{ t('restocking.table.quantity') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.lineTotal') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="item in candidates"
                :key="item.sku"
                :class="{ 'row-disabled': !recommendedSkus.has(item.sku) }"
              >
                <td class="col-check">
                  <input
                    type="checkbox"
                    :checked="selectedSkus.has(item.sku)"
                    :disabled="!recommendedSkus.has(item.sku)"
                    :aria-label="item.sku"
                    @change="toggleItem(item.sku)"
                  />
                </td>
                <td>
                  <strong>{{ item.sku }}</strong>
                </td>
                <td>
                  {{ item.name }}
                  <span v-if="!recommendedSkus.has(item.sku)" class="muted-note">
                    ({{ t('restocking.notRecommended') }})
                  </span>
                </td>
                <td>
                  <span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span>
                </td>
                <td>{{ item.quantity }}</td>
                <td>{{ currencySymbol }}{{ item.unit_cost.toLocaleString() }}</td>
                <td>
                  <strong>{{ currencySymbol }}{{ item.lineCost.toLocaleString() }}</strong>
                </td>
                <td>{{ item.lead_time_days }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'

const { t, currentCurrency } = useI18n()

const currencySymbol = computed(() => {
  return currentCurrency.value === 'JPY' ? '¥' : '$'
})

const loading = ref(true)
const error = ref(null)
const forecasts = ref([])
const budget = ref(0)
const selectedSkus = ref(new Set())
const submitting = ref(false)
const submitError = ref(null)
const successOrder = ref(null)

// Candidate rule: restock quantity is the forecasted growth in demand
// (forecasted - current). Items with no growth are dropped. Candidates are
// ranked by growth % ((forecasted - current) / current), highest first, so the
// fastest-growing items get budget priority.
const candidates = computed(() => {
  return (
    forecasts.value
      .map((f) => {
        const quantity = Math.max(0, f.forecasted_demand - f.current_demand)
        return {
          sku: f.item_sku,
          name: f.item_name,
          trend: f.trend,
          quantity,
          unit_cost: f.unit_cost,
          lead_time_days: f.lead_time_days,
          lineCost: quantity * f.unit_cost,
          // Integer cents so the greedy fill compares exact values (see recommended)
          lineCents: Math.round(quantity * f.unit_cost * 100),
          // Guard against division by zero when current demand is 0
          growth: f.current_demand > 0 ? quantity / f.current_demand : Infinity,
        }
      })
      .filter((c) => c.quantity > 0)
      // Items with current_demand 0 get Infinity growth and rank first. Infinity - Infinity
      // is NaN, which sort treats as 0, so tied Infinity items are considered equal.
      .sort((a, b) => b.growth - a.growth)
  )
})

// Slider max: total cost of all candidates, rounded up to the next 100
const maxBudget = computed(() => {
  const total = candidates.value.reduce((sum, c) => sum + c.lineCost, 0)
  return Math.ceil(total / 100) * 100
})

// Greedy fill in ranked order. If an item's line cost does not fit in the
// remaining budget it is skipped (not a stop condition), so later and cheaper
// items can still use the leftover budget. Costs and the remaining budget are
// tracked in integer cents so floating-point drift (e.g. 0.1 + 0.2) can't make
// an item that exactly fits look like it exceeds the budget.
const recommended = computed(() => {
  let remainingCents = Math.round(budget.value * 100)
  const picked = []
  for (const c of candidates.value) {
    if (c.lineCents <= remainingCents) {
      picked.push(c)
      remainingCents -= c.lineCents
    }
  }
  return picked
})

const recommendedSkus = computed(() => new Set(recommended.value.map((c) => c.sku)))

const resetSelection = () => {
  selectedSkus.value = new Set(recommendedSkus.value)
}

const clearBanners = () => {
  successOrder.value = null
  submitError.value = null
}

// Re-sync checked items to the recommendation whenever the budget changes.
// Banners are cleared too since they describe the previous budget/selection.
watch(budget, () => {
  clearBanners()
  resetSelection()
})

const toggleItem = (sku) => {
  clearBanners()
  // Replace the Set so Vue picks up the change
  const next = new Set(selectedSkus.value)
  if (next.has(sku)) next.delete(sku)
  else next.add(sku)
  selectedSkus.value = next
}

// Only recommended items can be checked, so selection never exceeds budget
const selectedItems = computed(() => {
  return candidates.value.filter(
    (c) => selectedSkus.value.has(c.sku) && recommendedSkus.value.has(c.sku),
  )
})

const selectedTotal = computed(() => selectedItems.value.reduce((sum, c) => sum + c.lineCost, 0))
const remainingBudget = computed(() => budget.value - selectedTotal.value)
// Order lead time is bounded by the slowest selected item
const estimatedLeadTime = computed(() => {
  return selectedItems.value.reduce((max, c) => Math.max(max, c.lead_time_days), 0)
})

const loadForecasts = async () => {
  try {
    loading.value = true
    error.value = null
    forecasts.value = await api.getDemandForecasts()
    // Default budget: 50% of max, rounded to the nearest 100
    budget.value = Math.round((maxBudget.value * 0.5) / 100) * 100
    resetSelection()
  } catch (err) {
    error.value = 'Failed to load demand forecasts: ' + err.message
    console.error(err)
  } finally {
    loading.value = false
  }
}

const placeOrder = async () => {
  if (selectedItems.value.length === 0 || submitting.value) return
  submitting.value = true
  submitError.value = null
  successOrder.value = null
  try {
    const order = await api.createRestockOrder({
      items: selectedItems.value.map((c) => ({
        sku: c.sku,
        name: c.name,
        quantity: c.quantity,
        unit_cost: c.unit_cost,
        lead_time_days: c.lead_time_days,
      })),
      budget: budget.value,
    })
    successOrder.value = order
    // Intentionally leave nothing ticked (rather than re-ticking the recommendation)
    // so another click on Place Order can't submit the identical order twice.
    // Moving the slider re-syncs ticks to the recommendation via the budget watcher.
    selectedSkus.value = new Set()
  } catch (err) {
    // FastAPI 422 returns detail as an array of objects; only show plain strings
    const detail = err.response?.data?.detail
    submitError.value = typeof detail === 'string' ? detail : t('restocking.submitFailed')
  } finally {
    submitting.value = false
  }
}

onMounted(loadForecasts)
</script>

<style scoped>
.budget-card {
  padding: 1.5rem;
  margin-bottom: 1.5rem;
}

.budget-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 0.75rem;
}

.budget-label {
  font-size: 0.875rem;
  font-weight: 600;
  color: #64748b;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.budget-value {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
}

.budget-slider {
  width: 100%;
  accent-color: #0f172a;
}

.budget-hint {
  margin-top: 0.5rem;
  font-size: 0.813rem;
  color: #64748b;
}

.card-header-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.place-order-btn {
  background: #0f172a;
  color: white;
  border: none;
  border-radius: 6px;
  padding: 0.5rem 1rem;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.col-check {
  width: 70px;
  text-align: center;
}

.row-disabled {
  opacity: 0.5;
}

.muted-note {
  font-size: 0.75rem;
  color: #64748b;
}

.empty-state {
  padding: 1.5rem;
  color: #64748b;
  text-align: center;
}

.banner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  padding: 0.75rem 1rem;
  border-radius: 8px;
  margin-bottom: 1.5rem;
  font-size: 0.875rem;
  font-weight: 500;
}

.banner-success {
  background: #d1fae5;
  border: 1px solid #10b981;
  color: #065f46;
}

.banner-error {
  background: #fee2e2;
  border: 1px solid #ef4444;
  color: #991b1b;
}

.banner-link {
  color: inherit;
  font-weight: 600;
  text-decoration: underline;
}
</style>

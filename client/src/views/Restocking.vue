<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="loadError" class="error">{{ loadError }}</div>
    <div v-else>
      <div class="card budget-card">
        <div class="budget-row">
          <label for="budget-slider" class="budget-label">{{ t('restocking.budget') }} (USD)</label>
          <div class="budget-input">
            <span class="prefix">$</span>
            <input
              v-model.number="budget"
              type="number"
              min="0"
              :max="maxBudget"
              step="1"
              :aria-label="t('restocking.budget')"
              @change="clampBudget"
            />
          </div>
        </div>
        <input
          id="budget-slider"
          v-model.number="budget"
          class="budget-slider"
          type="range"
          min="0"
          :max="sliderMax"
          :step="sliderStep"
          :style="{ '--fill': fillPercent + '%' }"
        />
        <div class="budget-scale">
          <span>$0</span>
          <span>{{ t('restocking.budgetHint', { max: usd(maxBudget) }) }}</span>
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.budget') }}</div>
          <div class="stat-value">{{ money(budget || 0) }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.plannedSpend') }}</div>
          <div class="stat-value">{{ money(plan.total_cost) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remaining') }}</div>
          <div class="stat-value">{{ money(Math.max((budget || 0) - plan.total_cost, 0)) }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.leadTime') }}</div>
          <div class="stat-value">{{ longestLeadTime ? t('restocking.days', { count: longestLeadTime }) : '-' }}</div>
        </div>
      </div>

      <div v-if="placedOrder" class="notice success" role="status">
        <span>{{ t('restocking.placed', { id: placedOrder.id, date: formatDate(placedOrder.expected_delivery) }) }}</span>
        <router-link to="/orders" class="notice-link">{{ t('restocking.viewOrders') }}</router-link>
      </div>
      <div v-if="orderError" class="notice danger" role="alert">{{ orderError }}</div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommended') }} ({{ plan.items.length }})</h3>
          <button class="place-order" :disabled="!plan.items.length || placing || refreshing" @click="placeOrder">
            {{ placing ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>
        <div v-if="!plan.items.length" class="empty">{{ t('restocking.noItems') }}</div>
        <div v-else class="table-container" :class="{ refreshing }">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.item') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th class="num">{{ t('restocking.table.quantity') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.lineTotal') }}</th>
                <th class="num">{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in plan.items" :key="item.sku">
                <td class="mono">{{ item.sku }}</td>
                <td>{{ translateProductName(item.name) }}</td>
                <td><span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span></td>
                <td class="num">
                  {{ item.quantity }}
                  <span v-if="item.partial" class="badge warning partial">{{ t('restocking.partial') }}</span>
                </td>
                <td class="num">{{ money(item.unit_cost) }}</td>
                <td class="num"><strong>{{ money(item.line_total) }}</strong></td>
                <td class="num">{{ t('restocking.days', { count: item.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-if="plan.unfunded.length" class="card muted">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.notFunded') }} ({{ plan.unfunded.length }})</h3>
          <span class="hint">{{ t('restocking.notFundedHint') }}</span>
        </div>
        <div class="table-container">
          <table>
            <tbody>
              <tr v-for="item in plan.unfunded" :key="item.sku">
                <td class="mono">{{ item.sku }}</td>
                <td>{{ translateProductName(item.name) }}</td>
                <td class="num">{{ item.quantity }}</td>
                <td class="num">{{ money(item.line_total) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrencyWithDecimals } from '../utils/currency'

const DEBOUNCE_MS = 250

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, currentLocale, translateProductName } = useI18n()

    const loading = ref(true)
    const loadError = ref(null)
    const refreshing = ref(false)
    const placing = ref(false)
    const orderError = ref(null)
    const placedOrder = ref(null)

    const budget = ref(0)
    const maxBudget = ref(0)
    const plan = ref({ items: [], unfunded: [], total_cost: 0 })

    // Whole-dollar slider; step is ~1% of the range so it moves smoothly at any data scale
    const sliderMax = computed(() => Math.ceil(maxBudget.value))
    const sliderStep = computed(() => Math.max(1, Math.round(sliderMax.value / 100)))
    const fillPercent = computed(() => (sliderMax.value ? Math.min(100, ((budget.value || 0) / sliderMax.value) * 100) : 0))

    const longestLeadTime = computed(() =>
      plan.value.items.reduce((max, item) => Math.max(max, item.lead_time_days), 0)
    )

    const money = (amount) => formatCurrencyWithDecimals(amount, currentCurrency.value, 2)
    const usd = (amount) => formatCurrencyWithDecimals(amount, 'USD', 2)

    const formatDate = (dateString) => {
      const date = new Date(dateString)
      if (isNaN(date.getTime())) return dateString
      return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
        year: 'numeric', month: 'short', day: 'numeric'
      })
    }

    // Only the latest request may update the table, so fast slider moves can't apply stale results
    let requestSeq = 0
    const fetchPlan = async () => {
      const seq = ++requestSeq
      refreshing.value = true
      try {
        const result = await api.getRestockRecommendations(budget.value || 0)
        if (seq !== requestSeq) return
        plan.value = result
        maxBudget.value = result.max_budget
      } catch (err) {
        if (seq === requestSeq) loadError.value = t('restocking.loadError')
        console.error('Failed to load restock recommendations:', err)
      } finally {
        if (seq === requestSeq) refreshing.value = false
      }
    }

    const loadInitial = async () => {
      try {
        loading.value = true
        loadError.value = null
        // First call learns the budget range, then start the slider halfway
        const empty = await api.getRestockRecommendations(0)
        maxBudget.value = empty.max_budget
        budget.value = Math.round(empty.max_budget / 2)
        await fetchPlan()
      } catch (err) {
        loadError.value = t('restocking.loadError')
        console.error('Failed to load restock recommendations:', err)
      } finally {
        loading.value = false
      }
    }

    let debounceTimer = null
    watch(budget, () => {
      if (loading.value) return
      placedOrder.value = null
      orderError.value = null
      clearTimeout(debounceTimer)
      debounceTimer = setTimeout(fetchPlan, DEBOUNCE_MS)
    })

    const clampBudget = () => {
      const value = Number(budget.value)
      budget.value = isNaN(value) ? 0 : Math.min(Math.max(value, 0), sliderMax.value)
    }

    const placeOrder = async () => {
      try {
        placing.value = true
        orderError.value = null
        placedOrder.value = await api.createRestockOrder(budget.value)
      } catch (err) {
        const detail = err.response?.data?.detail
        orderError.value = typeof detail === 'string' ? detail : t('restocking.orderError')
        console.error('Failed to place restock order:', err)
      } finally {
        placing.value = false
      }
    }

    onMounted(loadInitial)
    onBeforeUnmount(() => clearTimeout(debounceTimer))

    return {
      t,
      translateProductName,
      loading,
      loadError,
      refreshing,
      placing,
      orderError,
      placedOrder,
      budget,
      maxBudget,
      plan,
      sliderMax,
      sliderStep,
      fillPercent,
      longestLeadTime,
      money,
      usd,
      formatDate,
      clampBudget,
      placeOrder
    }
  }
}
</script>

<style scoped>
.budget-card {
  padding: 1.5rem;
  margin-bottom: 1.5rem;
}

.budget-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  margin-bottom: 1rem;
}

.budget-label {
  font-size: 0.813rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #64748b;
}

.budget-input {
  display: flex;
  align-items: center;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 0 0.75rem;
  background: white;
}

.budget-input:focus-within {
  border-color: #3b82f6;
  box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.15);
}

.budget-input .prefix {
  color: #64748b;
  font-weight: 600;
}

.budget-input input {
  border: none;
  outline: none;
  width: 8rem;
  padding: 0.5rem 0.25rem;
  font: inherit;
  font-size: 1.125rem;
  font-weight: 700;
  color: #0f172a;
  text-align: right;
}

.budget-slider {
  width: 100%;
  height: 6px;
  appearance: none;
  border-radius: 999px;
  background: linear-gradient(to right, #0f172a var(--fill), #e2e8f0 var(--fill));
  cursor: pointer;
}

.budget-slider::-webkit-slider-thumb {
  appearance: none;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: white;
  border: 2px solid #0f172a;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.2);
}

.budget-slider::-moz-range-thumb {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: white;
  border: 2px solid #0f172a;
}

.budget-slider:focus-visible {
  outline: 2px solid #3b82f6;
  outline-offset: 4px;
}

.budget-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.625rem;
  font-size: 0.813rem;
  color: #64748b;
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
}

.place-order {
  padding: 0.625rem 1.25rem;
  background: #0f172a;
  color: white;
  border: 1px solid #0f172a;
  border-radius: 8px;
  font: inherit;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s ease;
}

.place-order:hover:not(:disabled) {
  background: #1e293b;
}

.place-order:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.table-container {
  transition: opacity 0.15s ease;
}

.table-container.refreshing {
  opacity: 0.6;
}

.num {
  text-align: right;
  white-space: nowrap;
}

.mono {
  font-family: 'Monaco', 'Courier New', monospace;
  font-size: 0.813rem;
  color: #2563eb;
}

.partial {
  margin-left: 0.375rem;
  font-size: 0.688rem;
}

.empty {
  padding: 2.5rem;
  text-align: center;
  color: #64748b;
}

.muted {
  margin-top: 1.5rem;
  opacity: 0.75;
}

.muted .mono {
  color: #64748b;
}

.hint {
  font-size: 0.813rem;
  color: #64748b;
}

.notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 0.875rem 1.25rem;
  border-radius: 8px;
  margin-bottom: 1.5rem;
  font-size: 0.875rem;
  font-weight: 500;
}

.notice.success {
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  color: #166534;
}

.notice.danger {
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #991b1b;
}

.notice-link {
  color: #166534;
  font-weight: 600;
  white-space: nowrap;
}
</style>

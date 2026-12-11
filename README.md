# ChargeFlow AI

**Predictive & Grid-Aware EV Charging Optimisation**

ChargeFlow AI is an intelligent EV charging coordination platform that combines demand forecasting, explainable station allocation, grid-aware charging optimisation, and dynamic incentive pricing to reduce charging congestion and distribute demand more effectively across a network.

> **PoC Disclaimer:** ChargeFlow AI is currently demonstrated using a deterministic synthetic five-station network in Chennai. Station telemetry, charging sessions, EV requests, and benchmark scenarios are simulated and are not intended to represent live charging infrastructure.

---

## 📌 Problem Statement

Public Electric Vehicle (EV) fast-charging infrastructure can experience significant spatial and temporal demand imbalance:

- **Spatial Imbalance:** Drivers may cluster at popular charging locations, creating long queues while nearby stations remain underutilised.
- **Temporal & Grid Stress:** Uncoordinated peak arrivals can push simulated station demand toward or beyond configured grid capacity limits.
- **Driver Friction:** Congested stations can increase waiting times and make charging less predictable.
- **Economic Inefficiency:** Static pricing provides limited incentive for drivers to consider less-congested alternatives.
- **Poor Coordination:** Current charging decisions can be made without jointly considering distance, queue pressure, available chargers, grid headroom, and predicted future demand.

### Core Question

> **Can we predict charging demand, intelligently allocate incoming EVs, schedule charging within grid constraints, and influence driver behaviour to reduce network congestion?**

---

## 💡 Solution Overview

**ChargeFlow AI** addresses the problem through five coordinated components:

1. **Demand & Congestion Forecasting**
   - LightGBM regression model
   - Demand prediction 60 and 120 minutes ahead
   - Uses temporal, lag, rolling-demand, and station-level features

2. **Explainable Multi-Factor Station Allocation**
   - Transparent five-factor scoring model
   - Considers distance, availability, queue, grid headroom, and future load
   - Produces an interpretable station recommendation

3. **Grid-Aware Charging Scheduling**
   - PuLP-based Mixed Integer Linear Programming (MILP)
   - Allocates charging power while respecting configured grid, charger, and EV charging-rate constraints
   - Distinguishes actively charging and deferred EVs

4. **Dynamic Incentive Pricing**
   - Adjusts station prices according to congestion, queue pressure, and predicted future congestion
   - Makes underutilised stations more attractive and congested stations less attractive

5. **Interactive Operator & Driver Interfaces**
   - React-based operations dashboard
   - Geospatial station monitoring
   - Peak-demand and grid-constraint simulations
   - Driver station recommendation portal
   - Before-versus-after benchmark comparison

---

## 🏗️ Architecture & System Design

```text
+-------------------------------------------------------------------------------+
|                              ChargeFlow AI                                    |
+-------------------------------------------------------------------------------+

       [ EV Driver Requests ]                 [ Simulated Grid Telemetry ]
                 │                                      │
                 └──────────────────┬───────────────────┘
                                    ▼
              +---------------------------------------------+
              |              FastAPI Backend                |
              |                                             |
              |  /api/stations   /api/forecast              |
              |  /api/allocate   /api/schedule              |
              |  /api/simulate/* /api/metrics               |
              +-------------------------┬-------------------+
                                        │
                                        ▼
              +---------------------------------------------+
              |          Core Decision Engines              |
              |                                             |
              |  1. LightGBM Demand Forecasting             |
              |  2. Explainable Station Scoring             |
              |  3. PuLP / MILP Charging Scheduler          |
              |  4. Dynamic Incentive Pricing               |
              +-------------------------┬-------------------+
                                        │
                    ┌───────────────────┼───────────────────┐
                    ▼                   ▼                   ▼
             Station State       Charging Schedule    Price / Incentive
                    │                   │                   │
                    └───────────────────┼───────────────────┘
                                        ▼
              +---------------------------------------------+
              |          React Operator Dashboard           |
              |                                             |
              |  • Station Map                              |
              |  • KPI Cards                                |
              |  • Grid Load Charts                         |
              |  • Queue & Wait Indicators                  |
              |  • Demand Forecast Visualisation            |
              |  • Simulation Controls                      |
              |  • Before / After Benchmark                 |
              +---------------------------------------------+
                                        │
                                        ▼
              +---------------------------------------------+
              |              Driver Portal                  |
              |                                             |
              |  • Current Location                         |
              |  • Battery / Target SOC                     |
              |  • Recommended Station                      |
              |  • Score Breakdown                          |
              |  • Price & Incentive                        |
              |  • Alternative Stations                     |
              +---------------------------------------------+
```

---

## 📐 Core Decision Engines

### 1. Explainable Multi-Factor Station Allocation

For an incoming EV request $e$ and candidate station $s$, ChargeFlow computes five normalised scores in the range $[0, 1]$, where $1.0$ represents the most favourable condition:

$$\text{Score}(s, e) = w_d \cdot S_{\text{dist}} + w_a \cdot S_{\text{avail}} + w_q \cdot S_{\text{queue}} + w_h \cdot S_{\text{headroom}} + w_f \cdot S_{\text{future}}$$

#### Default Weight Configuration

| Factor | Weight ($w$) |
|---|:---:|
| **Distance** | 25% ($0.25$) |
| **Availability** | 25% ($0.25$) |
| **Queue** | 20% ($0.20$) |
| **Grid Headroom** | 20% ($0.20$) |
| **Future Load** | 10% ($0.10$) |

#### Component Formulations

- **Distance Score ($S_{\text{dist}}$):**
  $$S_{\text{dist}} = \max\left(0, 1 - \frac{d_{\text{km}}}{20}\right)$$
  *A closer station receives a higher score, with the score clipped at zero beyond the 20 km threshold.*

- **Availability Score ($S_{\text{avail}}$):**
  $$S_{\text{avail}} = \frac{N_{\text{avail}}}{\max(N_{\text{total}}, 1)}$$
  *Stations with more available charging capacity receive a higher score.*

- **Queue Score ($S_{\text{queue}}$):**
  $$S_{\text{queue}} = \max\left(0, 1 - \frac{L_{\text{queue}}}{\max(2 \times N_{\text{total}}, 1)}\right)$$
  *Stations with shorter queues receive a higher score.*

- **Grid Headroom Score ($S_{\text{headroom}}$):**
  $$S_{\text{headroom}} = \text{clip}\left(\frac{P_{\text{limit}} - P_{\text{load}}}{\max(P_{\text{limit}}, 1)}, 0, 1\right)$$
  *Stations with more unused transformer/grid capacity receive a higher score.*

- **Future Load Score ($S_{\text{future}}$):**
  $$S_{\text{future}} = 1 - U_{\text{pred}}$$
  *A station predicted to remain lightly utilised receives a higher score. If a prediction is unavailable, a neutral default of 0.5 is used.*

#### Final Recommendation
The final station score is a weighted combination of these five factors. The Driver Portal exposes the score breakdown transparently so that recommendations can be explained rather than presented as a black-box decision.

---

### 2. Grid-Aware Charging Scheduling — PuLP MILP

For each assigned EV $i$, the optimiser determines:
- $P_i \ge 0$: Charging power in kW
- $z_i \in \{0, 1\}$: Binary status ($1$ = active charging, $0$ = deferred/queued)

#### Objective Function
$$\min \left[ \sum_{i} \lambda_i (1 - z_i) - \sum_{i} P_i \right]$$

where:
- $\lambda_i = 1000 + (100 - \text{SOC}_i)$ is the penalty for deferring EV $i$
- $z_i = 1$ indicates active charging; $z_i = 0$ indicates deferred charging

*Each deferral penalty is larger than any EV's maximum power, so the solver first starts as many EVs as the grid and free chargers allow, and only then spends spare headroom on faster charging. EVs with lower battery are costlier to defer, so they are served (and queued) first. The energy each EV needs is fixed, so its cost (energy × price) does not depend on the power chosen: cost is reported, not minimised.*

#### Constraints

1. **Grid Headroom Constraint:**
   $$\sum_{i} P_i \le P_{\text{limit}} - P_{\text{load}}$$
   *Total charging power assigned to EVs must remain strictly within available grid headroom ($P_{\text{limit}} - P_{\text{load}}$).*

2. **Charger Capacity Constraint:**
   $$\sum_{i} z_i \le N_{\text{free}}$$
   *The number of EVs started cannot exceed the station's currently free chargers ($N_{\text{free}}$).*

3. **EV Maximum Charging Rate:**
   $$P_i \le \min\left(P_{i, \text{max}},\ P_{\text{charger}}\right) \cdot z_i$$
   *An EV cannot receive more than its onboard maximum rate ($P_{i, \text{max}}$) or the per-charger limit ($P_{\text{charger}}$ = station max power / chargers).*

4. **Minimum Active Charging Power:**
   $$P_i \ge 10 \cdot z_i$$
   *An EV marked as active must receive at least 10 kW.*

#### Optimisation Output
The scheduler returns per-EV charging power, status (`charging`, `queued` or `not_needed`), estimated duration, cost, queue position and delay. Active EVs consume scheduled power; queued EVs join the station queue without consuming power and wait 12 min per queue position. If PuLP or its solver is unavailable, a greedy fallback applies the same rules.

> **PoC Note:** Target SOC is used to estimate energy requirement, duration, and cost. Deadline-aware energy fulfilment is not currently enforced as a hard MILP constraint and is planned as a future extension.

---

### 3. Dynamic Incentive Pricing

ChargeFlow adjusts station prices according to current and predicted network conditions:

$$\text{Price}_s = \text{BasePrice} + \Delta_{\text{congestion}} + \Delta_{\text{queue}} + \Delta_{\text{forecast}}$$

#### Pricing Parameters
- **Base Price:** ₹16.0 / kWh
- **Congestion Adjustment ($\Delta_{\text{congestion}}$):**
  - $-₹4.0$ / kWh at 0% utilisation
  - $₹0.0$ adjustment at 50% utilisation
  - $+₹5.0$ / kWh at 100% utilisation
- **Queue Adjustment ($\Delta_{\text{queue}}$):**
  - $+₹0.5$ / kWh per queued EV (capped at $+₹3.0$ / kWh)
- **Forecast Adjustment ($\Delta_{\text{forecast}}$):**
  - $+₹0.5$ / kWh for moderate predicted congestion ($>40\%$)
  - $+₹1.5$ / kWh for high predicted congestion ($>70\%$)
- **Price Bounds:** Minimum ₹10.0 / kWh, Maximum ₹25.0 / kWh

*The pricing mechanism encourages drivers to choose underutilised stations and disincentivises joining overcrowded hubs.*

---

## 📈 Demand Forecasting

ChargeFlow uses a LightGBM regression model to predict how many charging sessions will **start** at each station in a given hour:

- **Forecast Horizons:** 60 min and 120 min (the data is hourly), measured from the simulation clock (08:00 normally, 17:30 in the peak scenarios), not the wall clock.
- **Training data:** a complete station × hour grid; hours with no sessions count as 0, so every lag is a true time lag. The first 24 hours are dropped as warm-up.
- **Engineered Feature Groups** (defined once in `ml/feature_spec.py` and shared by training and serving):
  - Hour of day, day of week, weekend indicator, station identifier
  - Trailing demand means (3h, 6h, 12h) and demand lags (1h, 24h)
  - Morning/evening peak indicators and cyclical sine/cosine encodings
- **From arrivals to congestion:** expected concurrent sessions = predicted arrivals × mean session length (Little's law); dividing by the station's chargers gives predicted utilisation, and congestion risk rises from 0 at 50% to 1 at 100%.

**Cross-validation (3 time-ordered folds, synthetic data):**

| Method | MAE | RMSE |
|---|:---:|:---:|
| LightGBM | 0.340 | 0.449 |
| Seasonal profile (mean for station, weekday, hour) | 0.297 | 0.487 |
| Same hour yesterday | 0.485 | 0.855 |

LightGBM has the lowest squared error but not the lowest absolute error: on this synthetic data, demand depends almost only on station, hour and weekend, so a simple seasonal profile is hard to beat. `python ml/train.py` prints this comparison and saves it in `ml/models/metrics.json`.

> **Limitation:** the simulation has no live feed of past arrivals, so at serving time the lag and trailing-mean inputs come from each station's typical demand for that weekday and hour. Live queues and charger occupancy are not model inputs; the station scorer weighs them separately. With this data, predicted utilisation never exceeds about 41% of a station's chargers at any hour of the week, so congestion risk is always 0 and the forecast-based price surcharge never applies.

---

## 🧪 Simulation & Benchmarking

ChargeFlow includes a deterministic simulation environment for reproducible evaluation across three scenarios:

1. **Normal Scenario:** Balanced baseline demand across the network.
2. **Peak Demand Scenario:** A burst of incoming EV requests concentrated near ST01 (Central Chennai).
3. **Grid Constraint Scenario:** Derated transformer capacities at ST01 and ST03 to evaluate response under physical grid limits.

### Optimisation Flow

```text
EV Requests ──► Demand Forecast ──► Station Scoring ──► Station Assignment
                                                              │
                                                              ▼
Metrics ◄── Station State Update ◄── Per-EV Power ◄── PuLP MILP Scheduling
```

### Benchmark Results: Uncoordinated Baseline vs. ChargeFlow AI

> **Benchmark Context:** Results are generated deterministically using a synthetic 12-EV peak-demand scenario, without demand forecasts. They demonstrate the behaviour of the PoC under controlled conditions and are not real-world performance measurements.

Both strategies start from the same station snapshot, follow the same rules (an EV that starts takes a free charger and draws power; otherwise it joins the queue and waits 12 min per queue position), and are scored by the same function, `simulation/strategies.py: compute_metrics`.

| Metric | Uncoordinated Baseline | ChargeFlow AI Optimisation | Change |
|---|:---:|:---:|:---:|
| **EVs charging now / queued** | `1 / 11` | `12 / 0` | |
| **Average Waiting Time** | `154.0 min` | `0.0 min` | **-100%** |
| **Longest Wait** | `228 min` | `0 min` | |
| **Average Travel Distance** | `0.61 km` | `9.0 km` | *+8.4 km (trade-off)* |
| **Average Station Queue** | `5.2 EVs` | `3.0 EVs` | **-42.3%** |
| **Peak Grid Utilisation** | `107.0%` *(Overload)* | `95.0%` | **-11.2%** |
| **Stations Over Grid Limit** | `1` | `0` | **-1** |
| **Station Load Imbalance** | `79.3%` | `24.2%` | **-69.5%** |

The wait-time gain comes from sending EVs to stations with free chargers, which means driving further (about 9 km on average instead of under 1 km). In the grid-constraint scenario (`python simulation/benchmark.py grid_constraint`), ST01 is already over its derated limit before any EV arrives, so neither strategy can bring it back under: ChargeFlow avoids adding load there but still shows 1 station over the limit.

---

## 📁 Repository Structure

```text
chargeflow-ai/
├── README.md                           # Documentation
├── .gitignore                          # Git ignore rules
├── requirements.txt                    # Python dependencies
│
├── data/
│   ├── stations.csv                    # 5 synthetic Chennai demonstration stations
│   ├── charging_sessions.csv           # Historical synthetic charging sessions
│   ├── ev_requests.csv                 # Incoming synthetic EV requests
│   └── features.csv                    # Engineered ML feature dataset
│
├── backend/
│   └── app/
│       ├── main.py                     # FastAPI entry point & CORS
│       ├── api/
│       │   ├── stations.py             # GET /api/stations, GET /api/stations/{id}
│       │   ├── forecasting.py          # POST /api/forecast
│       │   ├── allocation.py           # POST /api/allocate
│       │   ├── scheduling.py           # POST /api/schedule
│       │   └── simulation.py           # POST /api/simulate/* & GET /api/metrics
│       └── core/
│           ├── optimizer.py            # PuLP MILP grid-constrained power scheduler
│           ├── scoring.py              # Explainable 5-factor scoring engine
│           └── pricing.py              # Dynamic behavioral incentive pricing
│
├── ml/
│   ├── generate_features.py            # Feature engineering pipeline
│   ├── feature_spec.py                 # Feature list + feature code shared by training and serving
│   ├── train.py                        # LightGBM trainer with time-ordered CV and baselines
│   ├── predict.py                      # Forecasts at the simulation clock (60 / 120 min)
│   └── models/
│       ├── demand_model.pkl            # Model bundle (not committed; created by train.py)
│       └── metrics.json                # Model validation metrics
│
├── simulation/
│   ├── generate_data.py                # Deterministic synthetic data generator
│   ├── simulator.py                    # State manager & scenario setup
│   ├── strategies.py                   # Baseline + ChargeFlow strategies and shared metrics
│   ├── baseline.py                     # Standalone baseline benchmark
│   ├── benchmark.py                    # Side-by-side comparative benchmark runner
│   └── scenarios/
│       ├── normal.json                 # Balanced baseline scenario
│       ├── peak.json                   # 12-EV surge scenario
│       └── grid_constraint.json        # Transformer capacity reduction scenario
│
├── frontend/
│   ├── package.json                    # React 19, Tailwind v4, Recharts, Leaflet
│   ├── vite.config.js                  # Vite bundler configuration
│   ├── index.html                      # HTML entry with dark theme
│   └── src/
│       ├── main.jsx                    # React root entry
│       ├── App.jsx                     # Top-level shell with navigation
│       ├── index.css                   # Tailwind v4 theme & custom utilities
│       ├── components/
│       │   ├── MapView.jsx             # Leaflet dark-theme map with status pins
│       │   ├── StationPanel.jsx        # Station utilisation & capacity cards
│       │   ├── DemandChart.jsx         # Multi-horizon demand forecast chart
│       │   ├── GridLoadChart.jsx       # Load vs. grid capacity bar chart
│       │   ├── QueuePanel.jsx          # Station queue length & wait badges
│       │   ├── Recommendation.jsx      # Transparent recommendation breakdown card
│       │   └── SimulationControls.jsx  # Interactive simulation scenario buttons
│       ├── pages/
│       │   ├── Dashboard.jsx           # Operator operations dashboard
│       │   └── DriverPortal.jsx        # Driver station finder & preset form
│       └── services/
│           └── api.js                  # Axios/Fetch REST API client
│
├── tests/
│   ├── test_scheduler_and_benchmark.py # Scheduler, benchmark and scenario regression tests
│   └── test_ml.py                      # Feature, train/serve consistency and forecast tests
│
└── demo/
    └── demo_script.md                  # Step-by-step presentation script
```

---

## 🛠️ Tech Stack

| Layer | Technology |
|---|---|
| **Frontend** | React 19, Vite, Tailwind CSS v4, Recharts, React Leaflet, Lucide React |
| **Backend** | Python 3.12, FastAPI, Pydantic, Uvicorn |
| **Machine Learning** | LightGBM, Scikit-learn, Pandas, NumPy, Joblib |
| **Optimisation** | PuLP with CBC Solver (Mixed Integer Linear Programming) |
| **Geospatial** | Leaflet with CartoDB Dark Matter tiles, Haversine Distance |
| **Data & Simulation** | Deterministic synthetic generator & scenario engine |

---

## ⚡ Quick Start & Installation

### 1. Prerequisites
- Python 3.10+ (Python 3.12 recommended)
- Node.js 18+ & npm

### 2. Backend Setup
```bash
# Navigate to project root
cd chargeflow-ai

# Create and activate virtual environment
python -m venv venv
# Windows:
.\venv\Scripts\activate
# Linux/macOS:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Train the forecasting model (required once: the model file is not committed)
python ml/train.py

# (Optional) Regenerate the synthetic data first
python simulation/generate_data.py

# Launch FastAPI backend server
python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --reload
```
*Backend runs on `http://localhost:8000` (Interactive Swagger docs at `http://localhost:8000/docs`).*

### 3. Frontend Setup
```bash
# Open a new terminal
cd chargeflow-ai/frontend

# Install dependencies
npm install

# Start Vite development server
npm run dev
```
*Frontend runs on `http://localhost:5173`.*

---

## 🔌 API Endpoints

| Method & Endpoint | Description |
|---|---|
| `GET /api/stations` | Retrieve live states for all stations |
| `GET /api/stations/{id}` | Retrieve individual station state & telemetry |
| `POST /api/forecast` | Generate multi-horizon demand forecasts |
| `POST /api/allocate` | Recommend optimal station with score breakdown |
| `POST /api/schedule` | Generate grid-constrained charging schedule via PuLP |
| `POST /api/simulate/peak` | Inject peak-demand surge scenario |
| `POST /api/simulate/grid-constraint` | Inject transformer constraint scenario |
| `POST /api/simulate/optimize` | Execute ChargeFlow AI two-stage optimisation |
| `POST /api/simulate/reset` | Reset simulation state to normal baseline |
| `GET /api/metrics` | Retrieve live network KPIs and comparison metrics |

---

## 🧪 Running the Benchmark

The comparative benchmark can be executed directly from the terminal without the frontend:

```bash
python simulation/benchmark.py                   # peak scenario
python simulation/benchmark.py grid_constraint   # derated transformers
```

This runs the deterministic scenario through both the Uncoordinated Baseline and ChargeFlow AI, scores both with the same metrics function, and prints the comparison.

### Tests

```bash
python -m unittest discover -s tests -v
```

The scheduler and benchmark tests need only PuLP. The ML tests need NumPy, pandas and scikit-learn, and the forecast tests also need a trained model (`python ml/train.py`); they are skipped when those are missing.

---

## 📍 Demonstration Geography

ChargeFlow AI uses a synthetic five-station network distributed across Chennai for demonstration purposes:

| Station ID | Demonstration Station | Latitude | Longitude |
|:---:|---|:---:|:---:|
| **ST01** | Central Chennai | 13.0827 | 80.2707 |
| **ST02** | Anna Nagar | 13.0850 | 80.2101 |
| **ST03** | T. Nagar | 13.0418 | 80.2341 |
| **ST04** | Adyar | 13.0067 | 80.2570 |
| **ST05** | OMR / Perungudi | 12.9650 | 80.2460 |

> **Disclaimer:** These are synthetic demonstration stations. They do not represent actual charging locations or live infrastructure. The underlying algorithms are geography-agnostic and can be configured for any regional charging network.

---

## 🔬 Limitations & Future Scope

### Current PoC Scope & Limitations
- **Simulated Telemetry:** Station telemetry, charging sessions, and EV requests are generated synthetically for reproducible evaluation.
- **External Factors:** Live traffic congestion, weather events, and utility SCADA signals are not currently ingested.
- **MILP Formulation:** Target SOC is used to estimate energy needs; strict departure deadlines are not currently enforced as hard linear constraints.
- **Simulated Pricing:** Pricing adjustments are demonstration incentives and do not process live financial transactions.

### Future Scope
1. **OCPP Gateway Integration:** Connect with physical chargers via OCPP 2.0.1 / ISO 15118 protocol for live telemetry and automated power modulation.
2. **Utility Demand Response:** Ingest OpenADR 2.0b / smart grid signals for automated transformer protection.
3. **Enriched Forecasting:** Integrate live traffic APIs, weather feeds, and event calendars into the LightGBM pipeline.
4. **Deadline-Aware MILP:** Formulate explicit time-indexed energy delivery constraints ensuring departure readiness.
5. **Network Scaling:** Expand the optimisation engine from 5 stations to large-scale multi-CPO regional networks.

---

## 🎬 Presentation Demo Flow

A complete presentation guide is available in [`demo/demo_script.md`](file:///c:/Users/advai/OneDrive/Documents/chargeflow-ai/demo/demo_script.md).

**Recommended Sequence:**
1. **Normal State:** Review balanced initial baseline (green markers, low wait).
2. **Simulate Peak:** Trigger 12-EV surge at ST01 (red alert, 84 min queue wait, ₹23.5/kWh price).
3. **Demand Forecast:** Inspect LightGBM multi-horizon congestion prediction.
4. **Run Optimisation:** Execute ChargeFlow AI (all 12 EVs start charging at stations with free chargers; no station over its grid limit).
5. **Review Comparison:** Examine Before vs. After delta table.
6. **Driver Portal:** Submit driver location to inspect transparent 5-factor scoring breakdown and incentive discounts.

---

## 📄 License

This project is developed as an academic / hackathon proof of concept.

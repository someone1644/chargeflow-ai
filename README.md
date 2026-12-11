# ChargeFlow AI

**Predictive, grid-aware coordination for EV charging networks**

ChargeFlow AI decides where incoming electric vehicles should charge and how much power each one should get. It forecasts demand at each station, recommends stations with a score you can read and question, schedules charging so stations stay within their grid limits, and nudges drivers with prices towards quieter stations.

> **This is a proof of concept.** Everything runs on synthetic data: five made-up stations in Chennai, generated charging history, and scripted demand surges. None of it describes real charging infrastructure, and the results below show how the system behaves in a controlled simulation, not how it would perform in the field.

---

## The problem

Public fast chargers tend to be busy in the wrong places at the wrong times.

- **Drivers cluster.** Everyone heads for the same well-known station, so it builds a long queue while chargers a few kilometres away sit idle.
- **Peaks stress the grid.** When many cars plug in at once, a station can draw more power than its transformer is rated for.
- **Waits are unpredictable.** A driver has no easy way to know which nearby station will actually get them charged soonest.
- **Prices don't help.** A flat price per kWh gives nobody a reason to try a less crowded station.
- **Nothing looks at the whole picture.** Distance, queues, free chargers, grid headroom and expected demand are rarely weighed together.

The question this project explores is simple: **if we can forecast demand, spread cars across stations sensibly, keep each station within its power limit and use price to influence drivers, how much congestion can we remove?**

---

## How it works

ChargeFlow has five parts:

1. **Demand forecasting.** A LightGBM model predicts how many charging sessions will start at each station in the coming hours.
2. **Station recommendation.** Each station gets a score from five factors (distance, free chargers, queue, grid headroom and forecast load), and the driver sees how much each factor contributed.
3. **Charging schedule.** An optimisation model (a mixed-integer linear program solved with PuLP) decides which cars start charging now and at what power, without exceeding a station's grid limit or its free chargers.
4. **Incentive pricing.** Prices rise at busy stations and fall at quiet ones, so drivers have a reason to spread out.
5. **Two web interfaces.** An operator dashboard with a live map, charts and scenario controls, and a driver portal that recommends a station and explains why.

```text
   Driver requests            Simulated station telemetry
          │                               │
          └───────────────┬───────────────┘
                          ▼
                  FastAPI backend  (/api/...)
                          │
     ┌──────────────┬─────┴──────────┬────────────────┐
     ▼              ▼                ▼                ▼
 Forecasting   Station scoring   Charging schedule   Pricing
 (LightGBM)    (5 factors)       (PuLP MILP)         (incentives)
     └──────────────┴─────┬──────────┴────────────────┘
                          ▼
         React operator dashboard  ·  Driver portal
```

---

## Station recommendation

For a driver and a candidate station, ChargeFlow works out five scores between 0 and 1, where 1 is best, and adds them up with fixed weights:

$$\text{Score} = 0.25\,S_{\text{dist}} + 0.25\,S_{\text{avail}} + 0.20\,S_{\text{queue}} + 0.20\,S_{\text{headroom}} + 0.10\,S_{\text{future}}$$

| Factor | Weight | How it is scored |
|---|:---:|---|
| **Distance** | 0.25 | $1 - d/20$ for a distance of $d$ km, so anything 20 km or further away scores 0. |
| **Availability** | 0.25 | The share of the station's chargers that are free right now. |
| **Queue** | 0.20 | $1 - q / (2N)$ for $q$ cars waiting and $N$ chargers, so a queue twice as long as the number of chargers scores 0. |
| **Grid headroom** | 0.20 | The share of the station's grid limit that is still unused. |
| **Forecast load** | 0.10 | One minus the forecast charger utilisation. If no forecast is available, this is a neutral 0.5. |

The highest total wins. The driver portal shows the breakdown, so a recommendation can always be explained.

**Departure time.** A driver can also say when they need to leave. For each station, ChargeFlow then estimates the drive (assuming an average city speed of 25 km/h), the expected wait in the queue and the time to charge to the target battery level, and works out when the car would be ready. Stations that get the car ready in time are listed first, in score order. If no station can make it, the one that finishes soonest is recommended, together with a note saying the departure time can't be met.

---

## Charging schedule

Once cars have been assigned to stations, the scheduler decides for each station which of its cars start charging now and how much power each one gets. For every car $i$ it chooses:

- $P_i$: charging power in kW
- $z_i$: 1 if the car starts charging now, 0 if it has to wait in the queue

It then minimises:

$$\sum_i \lambda_i (1 - z_i) \;-\; \sum_i P_i \qquad \text{with } \lambda_i = 1000 + (100 - \text{battery \%}_i)$$

In plain terms, the penalty for leaving a car waiting is far bigger than any one car's charging power (at most 150 kW). So the solver first starts as many cars as it can, and only then uses any spare capacity to make them charge faster. Cars with emptier batteries carry a slightly bigger penalty, so when there isn't room for everyone, they are served first, and they also go to the front of the queue.

The solution must respect four limits:

1. **Grid headroom:** the power given to all cars together can't exceed the station's grid limit minus its existing load.
2. **Free chargers:** the number of cars started can't exceed the number of chargers currently free.
3. **Power cap:** each car gets no more than its own maximum charging rate, and no more than one charger can deliver (the station's maximum power divided by its number of chargers).
4. **Minimum power:** a car that starts charging gets at least 10 kW.

Cost isn't part of the objective. The energy a car needs is fixed, so it costs the same whatever power is chosen; the scheduler reports it rather than minimising it.

The result lists, for every car, its power, its status (`charging`, `queued`, or `not_needed` if it is already at its target), how long charging will take, what it will cost, and, for queued cars, its place in the queue and an expected wait of 12 minutes per place. If PuLP or its solver isn't installed, a simple greedy method applies the same rules instead.

> **Limitation:** the schedule covers a single moment in time. It doesn't plan power over the coming hours, so it can't guarantee that every car will be fully charged by its departure time. That would need a time-indexed model (see *Future work*).

---

## Incentive pricing

Each station's price starts from a base of ₹16/kWh and is adjusted in three ways:

$$\text{Price} = 16 + \Delta_{\text{load}} + \Delta_{\text{queue}} + \Delta_{\text{forecast}}$$

- **Load:** scales linearly from a ₹4 discount at an idle station, through no change at 50% of the grid limit, to a ₹5 surcharge at 100%.
- **Queue:** adds ₹0.50 for every car waiting, up to ₹3.
- **Forecast:** adds ₹0.50 if the forecast congestion risk is above 40%, or ₹1.50 if it is above 70%.

The final price is kept between ₹10 and ₹25 per kWh. Cheaper prices at quiet stations and higher prices at crowded ones give drivers a reason to spread out.

---

## Demand forecasting

The model predicts **how many charging sessions will start at a station in a given hour**. It forecasts 60 and 120 minutes ahead (the data is hourly, so there is nothing finer), and it uses the simulation's clock rather than your computer's: 08:00 in the normal scenario, 17:30 in the peak scenarios.

**Training data.** The charging history is turned into one row per station per hour. Hours with no sessions are kept as zeros, so "one hour ago" in the data really means one hour ago. The first 24 hours are dropped because their history isn't known yet.

**Inputs.** The model sees:

- the hour, day of the week, whether it's a weekend, and which station it is
- demand in the previous hour and at the same hour the day before
- average demand over the previous 3, 6 and 12 hours
- flags for the morning and evening peaks, plus sine and cosine encodings of the hour and weekday

The list of inputs and the code that builds them live in one place, `ml/feature_spec.py`, which both training and live prediction use, so the two can't drift apart.

**From arrivals to congestion.** The number of cars charging at once is roughly the arrivals per hour multiplied by the average session length (this is Little's law). Dividing by the number of chargers gives the expected utilisation. Congestion risk is 0 up to 50% utilisation and rises to 1 at 100%.

**How accurate is it?** The model is compared with two simple baselines on three time-ordered splits of the data:

| Method | MAE | RMSE |
|---|:---:|:---:|
| LightGBM | 0.340 | 0.449 |
| Average for the same station, weekday and hour | 0.297 | 0.487 |
| Same hour yesterday | 0.485 | 0.855 |

To be upfront: LightGBM makes fewer large mistakes (lower RMSE), but the plain average beats it on typical error (MAE). That isn't surprising. The synthetic data was generated almost entirely from the station, the hour and whether it's a weekend, so there is little left for a model to discover. Running `python ml/train.py` prints this comparison and saves it to `ml/models/metrics.json`.

> **Limitations:** the simulation has no live record of recent arrivals, so when making a live forecast, the "previous hours" are filled in with each station's typical demand for that weekday and hour. Live queues and charger occupancy are not model inputs; the recommendation score handles those directly. With this data, forecast utilisation never goes above about 41% at any hour of the week, so congestion risk is always 0 and the forecast part of the price never kicks in.

---

## Simulation and benchmark results

The simulator is deterministic, so every run gives the same numbers. It has three scenarios:

1. **Normal:** the stations as described in `data/stations.csv`, at 08:00.
2. **Peak demand:** at 17:30, Central Chennai (ST01) is already near its grid limit with eight cars queuing, and twelve more cars arrive close by.
3. **Grid constraint:** the same surge, but the transformers at ST01 and ST03 are derated (to 400 kW and 280 kW).

Every scenario starts again from the original station data, so running them in any order gives the same result.

The benchmark compares ChargeFlow with an **uncoordinated baseline**, where every driver simply goes to the nearest station. To keep the comparison fair, both strategies start from the same situation and follow the same rules: a car that finds a free charger starts charging and draws power, and any other car joins the queue and waits 12 minutes per place in line. Both are scored by the same function (`compute_metrics` in `simulation/strategies.py`).

**Peak-demand scenario, 12 arriving cars, without forecasts:**

| Metric | Nearest station | ChargeFlow AI | Change |
|---|:---:|:---:|:---:|
| Cars charging now / waiting | 1 / 11 | 12 / 0 | |
| Average wait | 154 min | 0 min | −100% |
| Longest wait | 228 min | 0 min | |
| Average distance driven | 0.6 km | 9.0 km | +8.4 km |
| Average queue per station | 5.2 cars | 3.0 cars | −42% |
| Highest station load (share of grid limit) | 107% | 95% | −11% |
| Stations over their grid limit | 1 | 0 | −1 |
| Load imbalance between stations | 79% | 24% | −70% |

Under the baseline, all twelve cars go to Central Chennai, which has a single free charger: one car starts charging and pushes the station over its limit, and the other eleven queue. ChargeFlow sends them to Anna Nagar, Adyar and OMR, where there are free chargers and spare grid capacity, so every car starts straight away and no station is overloaded.

The cost is distance: drivers travel about 9 km on average instead of under 1 km. Whether that is worth it depends on how much a driver values their time compared with the drive. The distance weight in the score is the setting to change if you want a different balance.

In the grid-constraint scenario (`python simulation/benchmark.py grid_constraint`), ST01's existing load is already above its derated limit before any new car arrives. ChargeFlow doesn't add any load there, but it can't bring the station back under the limit, so both strategies show one station over its limit.

---

## Getting started

You'll need Python 3.10 or newer (3.12 is recommended) and Node.js 18 or newer with npm.

### Backend

```bash
cd chargeflow-ai

# Create and activate a virtual environment
python -m venv venv
.\venv\Scripts\activate          # Windows
source venv/bin/activate         # macOS / Linux

pip install -r requirements.txt

# Train the forecasting model. You need to do this once: the trained model isn't stored in Git.
python ml/train.py

# Start the API
python -m uvicorn backend.app.main:app --port 8000 --reload
```

The API runs at `http://localhost:8000`, with interactive documentation at `http://localhost:8000/docs`. The model is loaded when the server starts. If you skip the training step, everything still works except the forecasts.

To regenerate the synthetic data from scratch, run `python simulation/generate_data.py` before training.

### Frontend

In a second terminal:

```bash
cd chargeflow-ai/frontend
npm install
npm run dev
```

Then open `http://localhost:5173`. The development server passes `/api` requests on to the backend on port 8000.

### Benchmark and tests

You can run the benchmark straight from the terminal, without the frontend:

```bash
python simulation/benchmark.py                   # peak-demand scenario
python simulation/benchmark.py grid_constraint   # with derated transformers
```

And the test suite:

```bash
python -m unittest discover -s tests -v
```

The scheduler, benchmark and recommendation tests only need PuLP and FastAPI. The forecasting tests also need NumPy, pandas and scikit-learn, plus a trained model; if any of those are missing, the tests are skipped rather than failed.

> **Windows tip:** if importing NumPy fails with *"An Application Control policy has blocked this file"*, Windows Smart App Control is blocking NumPy's compiled libraries inside the virtual environment. Using a Python installation where NumPy is allowed to load is the simplest workaround.

---

## API

| Endpoint | What it does |
|---|---|
| `GET /api/stations` | All stations with their load, queue, price and forecast |
| `GET /api/stations/{id}` | A single station |
| `POST /api/forecast` | Forecasts for one station (including 60 and 120 minutes ahead) or for all stations, at the simulation time or at a given hour and weekday |
| `POST /api/allocate` | Recommends a station for a driver, with the score breakdown, prices and, optionally, whether each station can meet a departure time |
| `POST /api/schedule` | Works out a charging schedule for one car at one station |
| `POST /api/simulate/peak` | Starts the peak-demand scenario |
| `POST /api/simulate/grid-constraint` | Starts the grid-constraint scenario |
| `POST /api/simulate/optimize` | Lets ChargeFlow assign and schedule the waiting cars, and returns the before-and-after comparison |
| `POST /api/simulate/reset` | Returns to the normal scenario |
| `GET /api/metrics` | Network-wide figures for the dashboard and the latest comparison |

Requests are validated: for example, the target battery level has to be higher than the current one, and an unknown station ID returns a 404.

---

## Project layout

```text
chargeflow-ai/
├── data/                     Synthetic stations, charging history, EV requests and model features
├── backend/app/
│   ├── main.py               FastAPI application
│   ├── api/                  One module per group of endpoints
│   └── core/
│       ├── scoring.py        Five-factor station score
│       ├── optimizer.py      Charging schedule (PuLP, with a greedy fallback)
│       └── pricing.py        Incentive pricing and wait estimates
├── ml/
│   ├── feature_spec.py       Model inputs, shared by training and live prediction
│   ├── generate_features.py  Builds the hourly training table
│   ├── train.py              Trains the model and compares it with the baselines
│   ├── predict.py            Live forecasts at the simulation time
│   └── models/               metrics.json (committed); demand_model.pkl (created by train.py)
├── simulation/
│   ├── generate_data.py      Generates the synthetic data
│   ├── simulator.py          Simulation state and scenarios
│   ├── strategies.py         Baseline and ChargeFlow strategies, and the shared scoring
│   ├── benchmark.py          Side-by-side comparison from the command line
│   ├── baseline.py           Baseline results on their own
│   └── scenarios/            Descriptions of each scenario (for reference; the code doesn't read them)
├── frontend/src/
│   ├── pages/                Operator dashboard and driver portal
│   ├── components/           Map, charts, station cards, controls, recommendation card
│   └── services/api.js       Calls to the backend
├── tests/                    Scheduler, benchmark, forecasting and recommendation tests
└── demo/demo_script.md       A step-by-step script for presenting the project
```

**Built with:** React 19, Vite, Tailwind CSS 4, Recharts and React Leaflet (with OpenStreetMap tiles) for the frontend; Python, FastAPI and Pydantic for the backend; LightGBM, scikit-learn and pandas for forecasting; and PuLP with the CBC solver for the charging schedule.

---

## Demo stations

| ID | Area | Latitude | Longitude |
|:---:|---|:---:|:---:|
| ST01 | Central Chennai | 13.0827 | 80.2707 |
| ST02 | Anna Nagar | 13.0850 | 80.2101 |
| ST03 | T. Nagar | 13.0418 | 80.2341 |
| ST04 | Adyar | 13.0067 | 80.2570 |
| ST05 | OMR / Perungudi | 12.9650 | 80.2460 |

These locations are only for the demonstration and don't correspond to real charging stations. Nothing in the algorithms is specific to Chennai.

---

## Limitations and future work

**What this version doesn't do:**

- All data is synthetic. There is no connection to real chargers, traffic, weather or the power grid.
- The charging schedule covers a single moment and doesn't plan power over time, so departure times affect which station is recommended but aren't guaranteed by the schedule.
- On this data, the forecasting model doesn't beat a simple average on typical error, and forecast congestion risk never rises above zero.
- Travel time assumes a constant 25 km/h, and every car is assumed to have a 60 kWh battery.
- Prices are illustrative; no payments are involved.

**Where it could go next:**

1. **Real chargers:** connect through OCPP 2.0.1 / ISO 15118 for live status and remote power control.
2. **Grid signals:** respond to utility demand-response events (for example OpenADR 2.0b) to protect transformers.
3. **Better forecasts:** train on real charging history and add traffic, weather and events, then check whether the model beats the simple baselines.
4. **Planning over time:** schedule power over the coming hours so every car is charged by its departure time.
5. **Larger networks:** scale from five stations to whole regions with several operators.

---

## Presenting it

[`demo/demo_script.md`](demo/demo_script.md) has a complete presentation script. In short:

1. **Start in the normal scenario:** every station is green and waits are short.
2. **Simulate peak demand:** Central Chennai turns red, its queue wait jumps to over an hour and its price rises.
3. **Show the forecast chart:** sessions expected per station at 17:00 in the simulation, with the model's accuracy next to the baseline's.
4. **Run the optimisation:** all twelve cars start charging at stations with free chargers, and no station exceeds its grid limit.
5. **Walk through the comparison table:** include the trade-off that drivers travel further.
6. **Open the driver portal:** enter a location and a departure time, and show the score breakdown, the timing estimate and any price discount.

---

## License

This project was built as an academic / hackathon proof of concept.

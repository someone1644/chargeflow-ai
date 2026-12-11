import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, Cell } from 'recharts';
import { TrendingUp } from 'lucide-react';

const getColor = (risk) => {
  if (risk > 0.6) return '#ef4444';
  if (risk > 0.3) return '#f59e0b';
  return '#10b981';
};

function formatTime(iso) {
  if (!iso) return null;
  const d = new Date(iso);
  return d.toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}

export default function DemandChart({ stations, modelMetrics }) {
  if (!stations?.length) return null;

  const withForecast = stations.filter((s) => s.prediction && s.prediction.predicted_demand !== undefined);
  const forecastTime = withForecast[0]?.prediction?.forecast_time;

  const data = stations.map((s) => ({
    name: s.station_id,
    fullName: s.name,
    demand: s.prediction?.predicted_demand ?? 0,
    util: Math.round((s.prediction?.predicted_utilisation ?? 0) * 100),
    risk: s.prediction?.congestion_risk ?? 0,
  }));

  const CustomTooltip = ({ active, payload }) => {
    if (!active || !payload?.length) return null;
    const d = payload[0].payload;
    return (
      <div className="bg-[#1a1f35] border border-[#2a3050] rounded-lg p-3 shadow-xl text-xs">
        <p className="font-semibold text-white mb-1">{d.fullName}</p>
        <p className="text-gray-400">Sessions starting: <span className="text-white font-mono">{d.demand}/h</span></p>
        <p className="text-gray-400">Predicted charger use: <span className="text-white font-mono">{d.util}%</span></p>
        <p className="text-gray-400">Congestion risk: <span style={{ color: getColor(d.risk) }} className="font-mono">{Math.round(d.risk * 100)}%</span></p>
      </div>
    );
  };

  const baseline = modelMetrics?.baselines?.seasonal_profile;

  return (
    <div className="rounded-xl border border-[#2a3050] p-5" style={{ background: 'linear-gradient(135deg, #1a1f35 0%, #111827 100%)' }}>
      <div className="flex items-center gap-2 mb-1">
        <TrendingUp size={18} className="text-purple-400" />
        <h3 className="text-sm font-semibold text-white">Predicted Demand</h3>
      </div>
      <p className="text-xs text-gray-500 mb-4">
        {forecastTime ? `Sessions starting per hour · ${formatTime(forecastTime)} (simulation time)` : 'Sessions starting per hour'}
      </p>

      {withForecast.length === 0 ? (
        <div className="h-[200px] flex items-center justify-center text-center text-xs text-gray-500 px-4">
          No forecast available. Train the model with <code className="mx-1 text-gray-300">python ml/train.py</code> and restart the backend.
        </div>
      ) : (
        <ResponsiveContainer width="100%" height={200}>
          <BarChart data={data} barCategoryGap="20%">
            <XAxis dataKey="name" tick={{ fill: '#6b7280', fontSize: 11 }} axisLine={false} tickLine={false} />
            <YAxis tick={{ fill: '#6b7280', fontSize: 11 }} axisLine={false} tickLine={false} />
            <Tooltip content={<CustomTooltip />} cursor={{ fill: 'rgba(255,255,255,0.02)' }} />
            <Bar dataKey="demand" radius={[6, 6, 0, 0]} maxBarSize={50}>
              {data.map((d, i) => (
                <Cell key={i} fill={getColor(d.risk)} fillOpacity={0.8} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      )}

      {modelMetrics && (
        <p className="text-[11px] text-gray-500 mt-3">
          {modelMetrics.model_type} CV MAE {modelMetrics.mae}
          {baseline && <> · seasonal baseline MAE {baseline.mae}</>}
        </p>
      )}
    </div>
  );
}

import { NavLink, Route, Routes } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, type Health, type ScrapeStatus } from './lib/api'
import Analytics from './pages/Analytics'
import Companies from './pages/Companies'
import JobDetail from './pages/JobDetail'
import LiveScrape from './pages/LiveScrape'
import MatchRun from './pages/MatchRun'
import Jobs from './pages/Jobs'
import Resumes from './pages/Resumes'
import ScrapeHealth from './pages/ScrapeHealth'

const nav = [
  { to: '/', label: 'Jobs' },
  { to: '/analytics', label: 'Analytics' },
  { to: '/companies', label: 'Companies' },
  { to: '/scrape', label: 'Live scrape' },
  { to: '/scrape-health', label: 'Scrape health' },
  { to: '/resumes', label: 'Resumes' },
]

function BackendStatus() {
  const { data, error, isLoading } = useQuery({
    queryKey: ['health'],
    queryFn: () => api<Health>('/health'),
  })
  if (isLoading) return <span className="text-gray-500">checking backend…</span>
  if (error) return <span className="text-rose-600" data-testid="backend-status">backend unreachable</span>
  return (
    <span className="text-gray-500" data-testid="backend-status">
      {data!.active_jobs.toLocaleString()} active jobs · {data!.companies} companies
    </span>
  )
}

function LiveDot() {
  const { data } = useQuery({
    queryKey: ['scrape-status'],
    queryFn: () => api<ScrapeStatus>('/scrape'),
    refetchInterval: 15000,
  })
  if (!data?.running) return null
  return <span className="ml-1 inline-block h-2 w-2 animate-pulse rounded-full bg-blue-600" title="A scrape is running" />
}

function NotFound() {
  return <p className="p-6 text-sm text-gray-600">Page not found.</p>
}

export default function App() {
  return (
    <div className="min-h-screen bg-gray-50 text-gray-900">
      <header className="sticky top-0 z-10 flex flex-wrap items-center gap-x-5 gap-y-1 border-b bg-white px-4 py-2.5 text-sm">
        <span className="font-bold tracking-tight">jobhunt</span>
        {nav.map((n) => (
          <NavLink
            key={n.to}
            to={n.to}
            end={n.to === '/'}
            className={({ isActive }) =>
              isActive ? 'font-semibold text-blue-700' : 'text-gray-700 hover:text-gray-900'
            }
          >
            {n.label}
            {n.to === '/scrape' && <LiveDot />}
          </NavLink>
        ))}
        <span className="ml-auto text-xs">
          <BackendStatus />
        </span>
      </header>
      <Routes>
        <Route path="/" element={<Jobs />} />
        <Route path="/jobs/:id" element={<JobDetail />} />
        <Route path="/analytics" element={<Analytics />} />
        <Route path="/companies" element={<Companies />} />
        <Route path="/scrape" element={<LiveScrape />} />
        <Route path="/scrape-health" element={<ScrapeHealth />} />
        <Route path="/resumes" element={<Resumes />} />
        <Route path="/resumes/:id" element={<Resumes />} />
        <Route path="/resumes/:id/matches/:runId" element={<MatchRun />} />
        <Route path="*" element={<NotFound />} />
      </Routes>
    </div>
  )
}

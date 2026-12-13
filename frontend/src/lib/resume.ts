// Types mirror backend/jobhunt/resume/schema.py and compute.py.

export type PartialDate = { year: number | null; month: number | null } | null
export type Location = { city: string | null; state: string | null; country: string | null } | null

export type Experience = {
  company: string
  title: string
  employment_type: string | null
  location: Location
  workplace_type: string | null
  start: PartialDate
  end: PartialDate
  is_current: boolean
  dates_raw: string | null
  description: string | null
  bullets: string[]
  achievements: string[]
  skills_used: string[]
  team_size_managed: number | null
}

export type Education = {
  institution: string
  degree_level: string | null
  degree_name: string | null
  field_of_study: string | null
  start: PartialDate
  end: PartialDate
  grade: string | null
  honors: string[]
  coursework: string[]
}

export type Skill = {
  name: string
  canonical_name: string
  category: string
  evidence: 'listed_only' | 'used_in_experience' | 'used_in_project'
}

export type Dated = { start?: PartialDate; end?: PartialDate; date?: PartialDate }

export type ResumeFacts = {
  contact: {
    name: string | null
    email: string | null
    phone: string | null
    location: Location
    links: { kind: string; url: string }[]
  }
  summary: string | null
  experience: Experience[]
  education: Education[]
  skills: Skill[]
  projects: ({ name: string; description: string | null; technologies: string[]; url: string | null } & Dated)[]
  certifications: ({ name: string; issuer: string | null } & Dated)[]
  awards: ({ title: string; issuer: string | null; description: string | null } & Dated)[]
  publications: ({ title: string; venue: string | null; url: string | null } & Dated)[]
  extracurriculars: ({
    kind: string
    organization: string | null
    role: string | null
    description: string | null
  } & Dated)[]
  interests: string[]
  languages: { language: string; proficiency: string | null }[]
  other_sections: { heading: string; content: string }[]
}

export type TargetRole = { title: string; fit: 'core' | 'adjacent' | 'stretch'; reason: string }

export type ResumeInferred = {
  headline: string
  seniority: string
  seniority_reason: string
  primary_function: string
  domains: string[]
  target_roles: TargetRole[]
  strengths: string[]
  search_keywords: string[]
}

export type ResumeComputed = {
  years_experience: number | null
  years_experience_incl_internships: number | null
  first_job_start: string | null
  highest_degree: string | null
  graduation_year: number | null
  years_since_graduation: number | null
  skill_years: Record<string, number>
  skill_last_used: Record<string, string>
}

export type ResumeSummary = {
  id: number
  filename: string
  is_test: boolean
  status: 'uploaded' | 'extracting' | 'ok' | 'failed'
  error: string | null
  model: string | null
  schema_version: number | null
  input_tokens: number | null
  output_tokens: number | null // includes reasoning_tokens
  reasoning_tokens: number | null
  cost_usd: number | null
  duration_s: number | null
  created_at: string
  extracted_at: string | null
  name: string | null
  headline: string | null
}

export type ResumeProfile = ResumeSummary & {
  parsed: { facts: ResumeFacts; inferred: ResumeInferred } | null
  computed: ResumeComputed | null
}

/** Multipart upload: the shared api() helper sends JSON, so this uses fetch directly. */
export async function uploadResume(file: File, isTest: boolean): Promise<ResumeProfile> {
  const body = new FormData()
  body.append('file', file)
  body.append('is_test', String(isTest))
  const res = await fetch('/api/resumes', { method: 'POST', body })
  if (!res.ok) {
    let detail = await res.text()
    try {
      detail = JSON.parse(detail).detail ?? detail
    } catch {
      /* not JSON */
    }
    throw new Error(`${res.status}: ${detail}`)
  }
  return res.json()
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export function fmtPartial(d: PartialDate): string {
  if (!d?.year) return ''
  return d.month ? `${MONTHS[d.month - 1]} ${d.year}` : String(d.year)
}

export function fmtRange(start: PartialDate | undefined, end: PartialDate | undefined, current = false) {
  const s = fmtPartial(start ?? null)
  const e = current ? 'Present' : fmtPartial(end ?? null)
  return s && e ? `${s} – ${e}` : s || e
}

export function fmtLocation(l: Location): string {
  return l ? [l.city, l.state, l.country].filter(Boolean).join(', ') : ''
}

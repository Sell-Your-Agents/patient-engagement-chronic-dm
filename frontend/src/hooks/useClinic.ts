import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiClient } from '../lib/apiClient'

export interface ClinicInfo {
  clinic_name: string
  agent_name: string
  now: string
  phone: string
  address: string
  hours: string
  fees: string
  emergency_number: string
  languages: { code: string; name: string }[]
  /** "none" = every request is pending until staff confirm */
  appointment_integration: string
  /** Callers asking for a person are transferred live */
  human_transfer: boolean
}

export interface HoursDay {
  /** 0 = Monday … 6 = Sunday */
  day: number
  open: boolean
  /** "HH:MM", clinic time */
  start: string
  end: string
}

export interface EmergencySettings {
  /** always = the emergency question on every call; after_hours = only while the clinic is closed */
  emergency_mode: 'always' | 'after_hours'
  /** Which number an emergency call is forwarded to */
  contact_choice: 'doctor' | 'emergency'
  doctor_number: string
  emergency_number: string
  /** Told to callers when no emergency number is saved */
  default_emergency_number: string
  hours: HoursDay[]
  is_open_now: boolean
  /** false until staff save once */
  saved: boolean
}

export type EmergencySettingsInput = Pick<
  EmergencySettings,
  'emergency_mode' | 'contact_choice' | 'doctor_number' | 'emergency_number' | 'hours'
>

export interface Doctor {
  id: number
  name: string
  specialty: string
  qualification: string | null
  treats: string
  /** 0 = Monday … 6 = Sunday */
  working_days: number[]
  /** Working hours ("HH:MM", clinic time); patients come any time within them (no fixed slots) */
  start_time: string
  end_time: string
  consultation_fee: string | null
  languages: string | null
  is_active: boolean
}

export type DoctorInput = Omit<Doctor, 'id'>

export interface KnowledgeItem {
  id: number
  /** service | faq | policy */
  category: string
  title: string
  content: string
  sort_order: number
  is_active: boolean
  updated_at: string
}

export type KnowledgeInput = Omit<KnowledgeItem, 'id' | 'updated_at'>

export function useClinicInfo() {
  return useQuery({
    queryKey: ['clinic', 'info'],
    queryFn: async () => (await apiClient.getClinicInfo()) as ClinicInfo,
    staleTime: 5 * 60 * 1000,
  })
}

export function useEmergencySettings() {
  return useQuery({
    queryKey: ['clinic', 'emergency-settings'],
    queryFn: async () => (await apiClient.getEmergencySettings()) as EmergencySettings,
  })
}

export function useSaveEmergencySettings() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: EmergencySettingsInput) => apiClient.saveEmergencySettings(data) as Promise<EmergencySettings>,
    onSuccess: (saved) => {
      qc.setQueryData(['clinic', 'emergency-settings'], saved)
      qc.invalidateQueries({ queryKey: ['clinic', 'info'] })
    },
  })
}

export function useDoctors() {
  return useQuery({
    queryKey: ['clinic', 'doctors'],
    queryFn: async () => (await apiClient.listClinicDoctors()) as Doctor[],
  })
}

export function useSaveDoctor() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, data }: { id: number | null; data: DoctorInput }) => apiClient.saveDoctor(id, data) as Promise<Doctor>,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['clinic', 'doctors'] }),
  })
}

export function useKnowledge() {
  return useQuery({
    queryKey: ['clinic', 'knowledge'],
    queryFn: async () => (await apiClient.listKnowledge()) as KnowledgeItem[],
  })
}

export function useSaveKnowledge() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, data }: { id: number | null; data: KnowledgeInput }) => apiClient.saveKnowledge(id, data) as Promise<KnowledgeItem>,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['clinic', 'knowledge'] }),
  })
}

export function useDeleteKnowledge() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => apiClient.deleteKnowledge(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['clinic', 'knowledge'] }),
  })
}

export function apiErrorMessage(err: any, fallback: string) {
  return err?.response?.data?.detail || fallback
}

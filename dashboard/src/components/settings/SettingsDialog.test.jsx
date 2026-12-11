import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import SettingsDialog from './SettingsDialog'
import api from '../../lib/api'
globalThis.IS_REACT_ACT_ENVIRONMENT = true
jest.mock('../../lib/api', () => ({ getSettings:jest.fn(), getProviderModels:jest.fn(), updateSettings:jest.fn(), getSpeechOptions:jest.fn(), previewSpeech:jest.fn() }))
jest.mock('../ui/dialog', () => ({ Dialog:({children})=>children, DialogContent:({children})=><div>{children}</div>, DialogHeader:({children})=><div>{children}</div>, DialogTitle:({children})=><h1>{children}</h1>, DialogDescription:({children})=><p>{children}</p> }))
jest.mock('../ui/scroll-area', () => ({ScrollArea:({children})=><div>{children}</div>}))
const fixture = { app:{llm_provider:'groq', name:'Aiden', user_name:'User', debug:false}, groq:{model:'test-model'}, speech:{}, meta:{} }
const speechOptions = {
  current:{}, gemini:{
    models:[{id:'gemini-3.8-flash-lite-tts',label:'Flash Lite TTS',note:'Fast, cheaper'}],
    voices:[{id:'Fola',name:'Fola',gender:'female',accent:'',note:'Clear'},{id:'Puck',name:'Puck',gender:'male',accent:'',note:'Upbeat'}],
  }, edge:{voices:[]},
}
let container,root
beforeEach(() => {
  jest.clearAllMocks(); localStorage.clear()
  api.getSettings.mockResolvedValue({settings:fixture})
  api.getProviderModels.mockResolvedValue({models:[], reachable:true})
  api.getSpeechOptions.mockResolvedValue(speechOptions)
  api.updateSettings.mockImplementation(settings=>Promise.resolve({settings}))
  container=document.createElement('div'); document.body.appendChild(container); root=createRoot(container)
})
afterEach(()=>{ act(()=>root.unmount()); container.remove() })
const open = async()=>act(async()=>root.render(<SettingsDialog open onOpenChange={()=>{}}/>))
test('appearance applies Phoenix immediately and saves the choice on this device', async()=>{
  await open()
  const phoenix = [...container.querySelectorAll('button')].find(button=>button.textContent.includes('Phoenix'))
  act(()=>phoenix.click())
  expect(document.documentElement.dataset.theme).toBe('phoenix')
  expect(localStorage.getItem('aiden-theme')).toBe('phoenix')
  expect(api.updateSettings).not.toHaveBeenCalled()
})
test('appearance has a Surface group: AMOLED black applies immediately and Normal restores it', async()=>{
  await open()
  const group = container.querySelector('[aria-labelledby="surface-heading"]')
  expect(container.querySelector('#surface-heading').textContent).toBe('Surface')
  const cards = [...group.querySelectorAll('button')]
  expect(cards.map(card=>card.querySelector('strong').textContent)).toEqual(['Normal','AMOLED black'])
  expect(group.textContent).toContain('Pure black background; only the accent colour changes.')
  expect(cards[0].getAttribute('aria-pressed')).toBe('true')
  act(()=>cards[1].click())
  expect(document.documentElement.dataset.surface).toBe('amoled')
  expect(localStorage.getItem('aiden-surface')).toBe('amoled')
  expect(document.documentElement.dataset.theme).not.toBe(undefined)
  expect(cards[1].getAttribute('aria-pressed')).toBe('true')
  act(()=>cards[0].click())
  expect(document.documentElement.hasAttribute('data-surface')).toBe(false)
  expect(api.updateSettings).not.toHaveBeenCalled()
})
test('system edits send the complete settings payload to the existing save API', async()=>{
  await open()
  act(()=>[...container.querySelectorAll('button')].find(button=>button.textContent==='System').click())
  const name = container.querySelector('input[aria-label="name"]')
  act(()=>{
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(name,'My Aiden')
    name.dispatchEvent(new Event('input',{bubbles:true}))
  })
  await act(async()=>container.querySelector('[aria-label="Save settings"]').click())
  expect(api.updateSettings).toHaveBeenCalledWith({...fixture,app:{...fixture.app,name:'My Aiden'}})
})

test('speech section shows the voice picker and saves a picked voice through the existing API', async()=>{
  await open()
  act(()=>[...container.querySelectorAll('button')].find(button=>button.textContent==='Speech').click())
  await act(async()=>{})
  expect(container.querySelector('input[aria-label="gemini_tts_voice"]')).toBeNull() // no more free-text TTS fields
  expect(container.querySelectorAll('[role="radio"]')).toHaveLength(2)
  expect(container.textContent).toContain('Gemini')
  expect(container.textContent).toContain('Edge')
  const saved = ()=>container.querySelector('[aria-label="Save settings"]')
  expect(saved().disabled).toBe(true)
  await act(async()=>container.querySelector('[aria-label="Use voice Puck"]').click())
  expect(container.textContent).toContain('Unsaved')
  await act(async()=>saved().click())
  expect(api.previewSpeech).not.toHaveBeenCalled()
  expect(api.updateSettings).toHaveBeenCalledWith({...fixture,speech:{gemini_tts_voice:'Puck'}})
})

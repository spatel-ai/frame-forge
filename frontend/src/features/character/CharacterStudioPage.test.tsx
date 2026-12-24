import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../api/client'
import CharacterStudioPage from './CharacterStudioPage'

const image = (name: string, size = 2048) => {
  const file = new File(['x'], name)
  Object.defineProperty(file, 'size', { value: size })
  return file
}
const MAIN = image('girl.png', 1.5 * 1024 * 1024)
const WALK = image('girl-walking.webp')
const STORY = 'The girl walks through a park and waves.'

const picture = (label: string, transparent = true) => ({
  label, pose: label.toLowerCase(), main: label === 'Main character', width: 300, height: 400, transparent,
})
const job = (change: Partial<api.YouTubeJob> = {}): api.YouTubeJob => ({
  id: 'c-1', status: 'queued', tier: 'standard', pipeline: 'animated-explainer', mode: 'standard',
  language: 'English', prompt: STORY, target_duration_seconds: 15, credits_held: 25, credits_captured: false,
  queue_position: 1, video_url: null, error: null, needs_review: false, editable: false,
  character_references: [picture('Main character'), picture('Walking pose')],
  created_at: '2026-12-24T00:00:00Z', updated_at: '2026-12-24T00:00:00Z', ...change,
})

let jobs: api.YouTubeJob[]
const create = vi.spyOn(api, 'createCharacterJob')
const createReady = vi.spyOn(api, 'createPredefinedCharacterJob')
const loadGallery = vi.spyOn(api, 'listPredefinedCharacters')
const ready = (id: string, name: string): api.PredefinedCharacter => ({
  id, name, description: `About ${name}.`, thumbnail_url: `/c/${id}/thumbnail`, sheet_url: `/c/${id}/sheet`,
  pictures: ['Front view', 'Walking'],
})

beforeEach(() => {
  jobs = []
  vi.spyOn(api, 'getYouTubeConfig').mockResolvedValue({
    enabled: true, tiers: [{ id: 'standard', label: '', description: '', credits_per_30s: 25 }],
  } as unknown as api.YouTubeConfig)
  vi.spyOn(api, 'listCharacterJobs').mockImplementation(async () => ({ items: jobs }))
  loadGallery.mockReset().mockResolvedValue({ items: [ready('mia', 'Mia'), ready('oliver', 'Oliver')] })
  createReady.mockReset().mockImplementation(async () => {
    jobs = [job({ character_name: 'Oliver' })]
    return jobs[0]
  })
  create.mockReset().mockImplementation(async () => {
    jobs = [job()]
    return jobs[0]
  })
})
afterEach(() => vi.clearAllMocks())

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter><CharacterStudioPage /></MemoryRouter>
    </QueryClientProvider>,
  )
  return userEvent.setup()
}
const mainInput = async () => (await screen.findByLabelText('Main character image')) as HTMLInputElement
const moreInput = () => screen.getByLabelText('More pictures') as HTMLInputElement
const generate = () => screen.getByRole('button', { name: /Generate Character Video/ })
const labelOf = (n: number) => screen.getByLabelText(`Picture ${n} shows`) as HTMLSelectElement
const alerts = () => screen.getAllByRole('alert').map((a) => a.textContent)

/** Chooses files as the file window would; `accept` does not protect the page (drag and drop skips it). */
const choose = (input: HTMLElement, ...files: File[]) => fireEvent.change(input, { target: { files } })
/** Sets the whole text at once: typing it key by key is slow and tests nothing here. */
const enter = (field: HTMLElement, value: string) => fireEvent.change(field, { target: { value } })

async function fill(user: ReturnType<typeof userEvent.setup>) {
  choose(await mainInput(), MAIN)
  choose(moreInput(), WALK)
  enter(screen.getByLabelText(/^Story/), STORY)
  await user.selectOptions(screen.getByLabelText('Video length'), '15')
  await user.click(screen.getByRole('checkbox'))
}

describe('Character Studio', () => {
  it('sends the chosen files, their labels, the story and the length', async () => {
    const user = renderPage()
    await fill(user)
    await user.click(generate())
    expect(await screen.findByText('Queued (#1 in queue)')).toBeTruthy()
    const [video, key] = create.mock.calls[0]
    expect(video.main).toBe(MAIN)
    expect(video.references.map((r) => [r.file, r.label])).toEqual([[WALK, 'Walking pose']])
    expect([video.prompt, video.durationSeconds]).toEqual([STORY, 15])
    expect(key).toBeTruthy()
  })

  it('makes a video with a ready-made character, without pictures or the permission box', async () => {
    const user = renderPage()
    await user.click(await screen.findByRole('radio', { name: /Oliver/ }))
    expect(screen.queryByLabelText('Main character image')).toBeNull()
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.getByAltText('Oliver: Front view, Walking').getAttribute('src')).toBe('/c/oliver/sheet')
    await user.click(generate())
    expect(alerts()).toEqual(['Tell the story in at least 10 characters and 2 words.'])
    enter(screen.getByLabelText(/^Story/), STORY)
    await user.click(generate())
    expect(await screen.findByText(/25 credits · Oliver/)).toBeTruthy()
    expect(createReady.mock.calls[0].slice(0, 2)).toEqual(['oliver', { prompt: STORY, durationSeconds: 30 }])
    expect(create).not.toHaveBeenCalled()
  })

  it('uses a new request key for another character and keeps uploaded pictures', async () => {
    createReady.mockRejectedValue(new api.NetworkError('Network error'))
    const user = renderPage()
    choose(await mainInput(), MAIN)
    enter(screen.getByLabelText(/^Story/), STORY)
    for (const name of [/Mia/, /Oliver/]) {
      await user.click(await screen.findByRole('radio', { name }))
      await user.click(generate())
      await screen.findByText('Network error')
    }
    const [first, second] = createReady.mock.calls
    expect([first[0], second[0]]).toEqual(['mia', 'oliver'])
    expect(second[2]).not.toBe(first[2])
    await user.click(screen.getByRole('radio', { name: /My own pictures/ }))
    expect(screen.getByText('girl.png')).toBeTruthy()
    expect(screen.queryByText('Network error')).toBeNull()
  })

  it('still takes uploads when the ready-made characters cannot be loaded', async () => {
    loadGallery.mockRejectedValue(new api.NetworkError('Network error'))
    const user = renderPage()
    expect(await screen.findByText('Could not load the ready-made characters')).toBeTruthy()
    await fill(user)
    await user.click(generate())
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1))
  })

  it('puts the files themselves in a multipart form', async () => {
    create.mockRestore()
    const fetched = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', { status: 202 }))
    await api.createCharacterJob(
      { main: MAIN, references: [{ file: WALK, label: 'Walking pose' }], prompt: STORY, durationSeconds: 15 }, 'k')
    const init = fetched.mock.calls[0][1] as RequestInit
    const body = init.body as FormData
    expect((body.get('main_image') as File).name).toBe('girl.png')
    expect((body.getAll('reference_images') as File[]).map((f) => f.name)).toEqual(['girl-walking.webp'])
    expect(body.getAll('reference_labels')).toEqual(['Walking pose'])
    expect([body.get('target_duration_seconds'), body.get('rights_confirmed')]).toEqual(['15', 'true'])
    // The browser must set the content type itself: it carries the boundary.
    expect(init.headers).toEqual({ 'Idempotency-Key': 'k' })
    fetched.mockRestore()
    vi.spyOn(api, 'createCharacterJob').mockImplementation(create)
  })

  it('shows the picture with its name and size, and can replace and remove it', async () => {
    const user = renderPage()
    choose(await mainInput(), MAIN)
    const card = screen.getByRole('group', { name: 'main character image' })
    expect(within(card).getByRole('img', { name: 'Preview of girl.png' }).getAttribute('src')).toBe('blob:test-preview')
    expect(within(card).getByText('girl.png')).toBeTruthy()
    expect(within(card).getByText('1.5 MB')).toBeTruthy()
    choose(screen.getByLabelText('Replace main character image', { selector: 'input' }), image('boy.jpeg'))
    expect(within(card).getByText('boy.jpeg')).toBeTruthy()
    expect(within(card).getByText('2 KB')).toBeTruthy()
    await user.click(within(card).getByRole('button', { name: 'Remove main character image' }))
    expect(screen.queryByText('boy.jpeg')).toBeNull()
    expect(screen.getByRole('button', { name: 'Browse Files: Main character image' })).toBeTruthy()
  })

  it('accepts pictures dropped on the page areas', async () => {
    renderPage()
    await mainInput()
    fireEvent.drop(screen.getByTestId('drop: Main character image'), { dataTransfer: { files: [MAIN] } })
    fireEvent.drop(screen.getByTestId('drop: More pictures'), {
      dataTransfer: { files: [WALK, image('girl-back.png'), image('IMG_2041.jpg')] },
    })
    expect(screen.getByText('girl.png')).toBeTruthy()
    // The file name fills in the label only when it says what the picture shows.
    expect([labelOf(1).value, labelOf(2).value, labelOf(3).value]).toEqual(['Walking pose', 'Back view', ''])
  })

  it('does not leave the page when a file is dropped beside the areas', async () => {
    renderPage()
    await mainInput()
    expect(fireEvent.drop(screen.getByLabelText('Video length'), { dataTransfer: { files: [MAIN] } })).toBe(false)
  })

  it.each([
    [image('notes.txt'), 'notes.txt: Use a PNG, JPG, JPEG or WebP picture.'],
    [image('girl.gif'), 'girl.gif: Use a PNG, JPG, JPEG or WebP picture.'],
    [image('empty.png', 0), 'empty.png: This file is empty.'],
    [image('big.png', 10 * 1024 * 1024 + 1), 'big.png: This picture is 10.1 MB. The limit is 10 MB.'],
  ])('refuses %o', async (file, message) => {
    renderPage()
    choose(await mainInput(), file)
    expect(alerts()).toEqual([message])
    // A good picture stays when its replacement is refused.
    choose(await mainInput(), MAIN)
    choose(screen.getByLabelText('Replace main character image', { selector: 'input' }), file)
    expect(alerts()).toEqual([message])
    expect(screen.getByText('girl.png')).toBeTruthy()
  })

  it('accepts exactly 10 MB', async () => {
    renderPage()
    choose(await mainInput(), image('girl.png', 10 * 1024 * 1024))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByText('10.0 MB')).toBeTruthy()
  })

  it('adds the good files of a choice, names the others, and stops at eight', async () => {
    const user = renderPage()
    await mainInput()
    choose(moreInput(), image('a.png'), image('b.pdf'), image('c.jpg'))
    expect(alerts()).toEqual(['b.pdf: Use a PNG, JPG, JPEG or WebP picture.'])
    choose(moreInput(), ...Array.from({ length: 7 }, (_, i) => image(`n${i}.png`)))
    expect(alerts()).toEqual(['n6.png: You can add up to 8 pictures.'])
    expect(screen.queryByLabelText('More pictures')).toBeNull()
    await user.selectOptions(labelOf(2), 'Sitting pose')
    await user.click(screen.getByRole('button', { name: 'Remove picture 1' }))
    expect(screen.getAllByLabelText(/^Picture \d shows$/)).toHaveLength(7)
    expect(labelOf(1).value).toBe('Sitting pose')
    choose(screen.getByLabelText('Replace picture 1', { selector: 'input' }), image('new.png'))
    expect(screen.getByText('new.png')).toBeTruthy()
    expect(labelOf(1).value).toBe('Sitting pose')
  })

  it('names every missing or wrong field, focuses the first, and sends nothing', async () => {
    const user = renderPage()
    await mainInput()
    choose(moreInput(), image('IMG_1.png'))
    await user.click(generate())
    expect(alerts()).toEqual([
      'Add the main picture of your character.',
      'Choose what this picture shows.',
      'Tell the story in at least 10 characters and 2 words.',
      'Confirm that you may use these pictures.',
    ])
    const browse = screen.getByRole('button', { name: 'Browse Files: Main character image' })
    await waitFor(() => expect(document.activeElement).toBe(browse))
    expect(create).not.toHaveBeenCalled()
  })

  it('does not send a file the browser cannot open as a picture', async () => {
    const user = renderPage()
    await fill(user)
    fireEvent.error(screen.getByRole('img', { name: 'Preview of girl.png' }))
    await user.click(generate())
    expect(alerts()).toEqual(['This file cannot be opened as a picture. Choose another one.'])
    expect(create).not.toHaveBeenCalled()
  })

  it('shows a server message under the picture it is about and keeps what was chosen', async () => {
    create.mockRejectedValue(
      new api.ApiError(422, 'x', 'reference_image_invalid', { 'reference_images.0': 'This file is not a readable picture.' }),
    )
    const user = renderPage()
    await fill(user)
    await user.click(generate())
    const row = screen.getByRole('group', { name: 'picture 1' })
    expect((await within(row).findByRole('alert')).textContent).toBe('This file is not a readable picture.')
    expect(within(row).getByText('girl-walking.webp')).toBeTruthy()
    expect((screen.getByLabelText(/^Story/) as HTMLTextAreaElement).value).toBe(STORY)
  })

  it('explains a request the server refuses as too large', async () => {
    create.mockRejectedValue(new api.ApiError(413, 'Request failed (413)'))
    const user = renderPage()
    await fill(user)
    await user.click(generate())
    expect(await screen.findByText(/too large to send together/)).toBeTruthy()
    expect(screen.queryByText('Request failed (413)')).toBeNull()
  })

  it('repeats the same request with the same key, and a changed one with a new key', async () => {
    create.mockRejectedValue(new api.NetworkError('Network error'))
    const user = renderPage()
    await fill(user)
    await user.click(generate())
    await screen.findByText('Network error')
    await user.click(generate())
    await waitFor(() => expect(create).toHaveBeenCalledTimes(2))
    await user.type(screen.getByLabelText(/^Story/), ' Then she sits.')
    await user.click(generate())
    await waitFor(() => expect(create).toHaveBeenCalledTimes(3))
    const keys = create.mock.calls.map((c) => c[1])
    expect(keys[1]).toBe(keys[0])
    expect(keys[2]).not.toBe(keys[0])
  })

  it('shows progress, the finished video, a failure, and pictures with a visible box', async () => {
    jobs = [
      job({ id: 'a', status: 'rendering', progress_latest: { at: '2026-12-24T00:00:00Z', text: 'Claude is drawing the scenes' } }),
      job({ id: 'b', status: 'completed', video_url: '/api/v1/youtube/jobs/b/video',
        character_references: [picture('Main character'), picture('Back view', false)] }),
      job({ id: 'c', status: 'failed', error: 'We could not make this video.' }),
    ]
    renderPage()
    expect(await screen.findByText('Claude is drawing the scenes')).toBeTruthy()
    expect(screen.getByLabelText(`Character video: ${STORY}`).getAttribute('src')).toBe('/api/v1/youtube/jobs/b/video')
    expect(screen.getByRole('alert').textContent).toBe('We could not make this video.')
    expect(screen.getByText(/a box shows around the character: Back view\./)).toBeTruthy()
  })
})

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AudioPlayer } from './AudioPlayer'

describe('AudioPlayer', () => {
  it('renders play button, progress scrubber, and formatted time', () => {
    render(<AudioPlayer src="blob:rec-1" label="Your recording" fallbackDuration={12} />)
    expect(screen.getByRole('region', { name: 'Your recording' })).not.toBeNull()
    expect(screen.getByRole('button', { name: 'Play Your recording' })).not.toBeNull()
    const slider = screen.getByRole('slider', { name: 'Playback progress' }) as HTMLInputElement
    expect(slider.max).toBe('12')
    expect(screen.getByText('0:00 / 0:12')).not.toBeNull()
  })

  it('toggles play/pause and updates progress on seek', async () => {
    const user = userEvent.setup()
    const playSpy = vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(async function (
      this: HTMLMediaElement,
    ) {
      fireEvent(this, new Event('play'))
    })
    const pauseSpy = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(function (
      this: HTMLMediaElement,
    ) {
      fireEvent(this, new Event('pause'))
    })

    const { container } = render(
      <AudioPlayer src="blob:rec-1" label="Your recording" fallbackDuration={15} />,
    )
    const audio = container.querySelector('audio') as HTMLAudioElement

    await user.click(screen.getByRole('button', { name: 'Play Your recording' }))
    expect(playSpy).toHaveBeenCalledTimes(1)
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Pause Your recording' })).not.toBeNull(),
    )

    const slider = screen.getByRole('slider', { name: 'Playback progress' }) as HTMLInputElement
    fireEvent.change(slider, { target: { value: '5' } })
    expect(audio.currentTime).toBe(5)
    expect(screen.getByText('0:05 / 0:15')).not.toBeNull()

    await user.click(screen.getByRole('button', { name: 'Pause Your recording' }))
    expect(pauseSpy).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Play Your recording' })).not.toBeNull()

    playSpy.mockRestore()
    pauseSpy.mockRestore()
  })

  it('shows an error alert when the audio fails to load', () => {
    const { container } = render(
      <AudioPlayer src="blob:bad" label="Your recording" fallbackDuration={5} />,
    )
    const audio = container.querySelector('audio') as HTMLAudioElement
    fireEvent(audio, new Event('error'))
    expect(screen.getByRole('alert').textContent).toMatch(/Unable to play recording/)
    expect((screen.getByRole('button', { name: 'Play Your recording' }) as HTMLButtonElement).disabled).toBe(true)
  })
})

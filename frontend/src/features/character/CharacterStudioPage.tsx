import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import {
  ApiError,
  createCharacterJob,
  createPredefinedCharacterJob,
  getYouTubeConfig,
  listPredefinedCharacters,
  predefinedCharactersKey,
  youtubeConfigKey,
  youtubeJobsKey,
} from '../../api/client'
import { Banner, Skeleton } from '../../components/feedback'
import { Button, Checkbox, Select, TextArea, countChars } from '../../components/form'
import { Card } from '../../components/layout'
import { errMsg } from '../../lib/util'
import { invalidateWallet, useWallet } from '../../lib/wallet'
import { CharacterGallery } from './CharacterGallery'
import { CharacterVideos } from './CharacterVideos'
import { ChosenPicture, PictureDropZone } from './PictureUpload'
import { LABELS, MAX_REFERENCES, guessLabel, pictureError } from './pictures'
import styles from './CharacterStudioPage.module.css'

/** Same limit as the server's `CreateCharacterJobIn`. */
const MAX_PROMPT_CHARS = 4000

const UNREADABLE = 'This file cannot be opened as a picture. Choose another one.'

type Reference = { key: number; file: File; label: string }
type Errors = Record<string, string>

function newKey(): string {
  return crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

export default function CharacterStudioPage() {
  const queryClient = useQueryClient()
  const { data: wallet } = useWallet()
  const config = useQuery({ queryKey: youtubeConfigKey, queryFn: getYouTubeConfig })

  // The gallery is part of the app, so it does not change while the page is open.
  const gallery = useQuery({ queryKey: predefinedCharactersKey, queryFn: listPredefinedCharacters, staleTime: Infinity })

  /** The chosen ready-made character; null while the customer uses their own pictures. */
  const [characterId, setCharacterId] = useState<string | null>(null)
  const [main, setMain] = useState<File | null>(null)
  const [references, setReferences] = useState<Reference[]>([])
  const [prompt, setPrompt] = useState('')
  const [duration, setDuration] = useState<15 | 30>(30)
  const [rights, setRights] = useState(false)
  const [errors, setErrors] = useState<Errors>({})
  /** Files from the last choice that were not added, each with the reason. */
  const [skipped, setSkipped] = useState<string[]>([])
  const nextRow = useRef(0)
  // One key per request the customer means to make; a changed form is a new request.
  const requestKey = useRef(newKey())
  const formRef = useRef<HTMLFormElement>(null)

  /** Shows the messages and moves to the first field at fault, in page order. */
  function showErrors(found: Errors) {
    setErrors(found)
    requestAnimationFrame(() => formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"], [data-invalid="true"]')?.focus())
  }
  function changed(field: string) {
    requestKey.current = newKey()
    setErrors(({ [field]: _gone, ...rest }) => rest)
  }

  const create = useMutation({
    mutationFn: () => {
      const video = { prompt: prompt.trim(), durationSeconds: duration }
      if (characterId) return createPredefinedCharacterJob(characterId, video, requestKey.current)
      if (!main) throw new Error('Add the main picture of your character.')
      return createCharacterJob({ main, references, ...video }, requestKey.current)
    },
    onSuccess: () => {
      // The pictures stay: the next video usually has the same character.
      requestKey.current = newKey()
      setPrompt('')
      setErrors({})
      void invalidateWallet(queryClient)
      void queryClient.invalidateQueries({ queryKey: youtubeJobsKey })
    },
    onError: (err) => {
      if (err instanceof ApiError) showErrors(err.fields)
    },
  })

  const pricePer30s = config.data?.tiers.find((t) => t.id === 'standard')?.credits_per_30s
  const tooFewCredits = !!wallet && pricePer30s !== undefined && wallet.available_credits < pricePer30s

  function submit(event: FormEvent) {
    event.preventDefault()
    if (create.isPending) return
    const found: Errors = {}
    if (!characterId) {
      if (!main) found.main_image = 'Add the main picture of your character.'
      else if (errors.main_image === UNREADABLE) found.main_image = UNREADABLE
      references.forEach((r, i) => {
        if (errors[`reference_images.${i}`] === UNREADABLE) found[`reference_images.${i}`] = UNREADABLE
        if (!r.label) found[`reference_labels.${i}`] = 'Choose what this picture shows.'
      })
    }
    const story = prompt.trim()
    if (story.length < 10 || story.split(/\s+/).length < 2) {
      found.prompt = 'Tell the story in at least 10 characters and 2 words.'
    } else if (countChars(story) > MAX_PROMPT_CHARS) {
      found.prompt = `Keep the story to ${MAX_PROMPT_CHARS} characters or fewer.`
    }
    if (!characterId && !rights) found.rights_confirmed = 'Confirm that you may use these pictures.'
    if (Object.keys(found).length > 0) {
      showErrors(found)
      return
    }
    setErrors({})
    create.mutate()
  }

  function updateReference(index: number, change: Partial<Reference>) {
    setReferences((rows) => rows.map((r, i) => (i === index ? { ...r, ...change } : r)))
    changed(change.file ? `reference_images.${index}` : `reference_labels.${index}`)
  }
  function chooseMain(file: File) {
    const error = pictureError(file)
    // A file that cannot be used never replaces a good one.
    if (error) return setErrors((all) => ({ ...all, main_image: `${file.name}: ${error}` }))
    setMain(file)
    changed('main_image')
  }
  function replaceReference(index: number, file: File) {
    const error = pictureError(file)
    if (error) return setErrors((all) => ({ ...all, [`reference_images.${index}`]: `${file.name}: ${error}` }))
    updateReference(index, { file })
  }
  function addReferences(files: File[]) {
    const problems: string[] = []
    const good = files.filter((file) => {
      const error = pictureError(file)
      if (error) problems.push(`${file.name}: ${error}`)
      return !error
    })
    const room = MAX_REFERENCES - references.length
    for (const file of good.slice(room)) problems.push(`${file.name}: You can add up to ${MAX_REFERENCES} pictures.`)
    const rows = good.slice(0, room).map((file) => ({ key: nextRow.current++, file, label: guessLabel(file.name) }))
    setReferences((all) => [...all, ...rows])
    setSkipped(problems)
    changed('reference_images')
  }
  function removeReference(index: number) {
    setReferences((rows) => rows.filter((_, i) => i !== index))
    requestKey.current = newKey()
    // Messages are kept by row number, so they would point at the wrong picture.
    setErrors((all) => Object.fromEntries(Object.entries(all).filter(([f]) => !f.startsWith('reference_'))))
    setSkipped([])
  }

  // The server in front of the API can refuse a large request before our own checks run.
  const tooLarge = create.error instanceof ApiError && create.error.status === 413
  const fieldFailed = Object.keys(errors).length > 0
  return (
    <div className={styles.page}>
      <header>
        <h1 className={styles.title}>Character Studio</h1>
        <p className={styles.subtitle}>
          Choose a character, or give us pictures of your own, and tell a story. The same character appears in every scene of an animated video.
        </p>
      </header>

      {config.isPending ? (
        <Skeleton height={320} />
      ) : config.isError ? (
        <Banner tone="warning" title="Could not load Character Studio">
          Check your connection and refresh the page.
        </Banner>
      ) : !config.data.enabled ? (
        <Banner tone="info" title="Character Studio is not available">
          Ask an administrator to turn on video generation.
        </Banner>
      ) : (
        <Card padding="lg">
          <form
            ref={formRef}
            className={styles.form}
            onSubmit={submit}
            // A picture dropped beside a drop area would otherwise open in place of this page.
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => e.preventDefault()}
            noValidate
          >
            {gallery.isSuccess && gallery.data.items.length > 0 && (
              <CharacterGallery
                characters={gallery.data.items}
                value={characterId}
                onChange={(id) => {
                  setCharacterId(id)
                  requestKey.current = newKey()
                  setErrors({})
                  create.reset()
                }}
              />
            )}
            {gallery.isError && (
              <Banner tone="warning" title="Could not load the ready-made characters">
                You can still upload your own pictures. Refresh the page to try again.
              </Banner>
            )}

            {!characterId && (
              <>
                <div className={styles.references}>
                  <div>
                    <p className={styles.legend}>
                      Main character image <span aria-hidden="true">*</span>
                    </p>
                    <p id="main-image-hint" className={styles.muted}>
                      Required. This picture decides who the character is. PNG, JPG, JPEG or WebP, up to 10 MB. A
                      see-through background looks best.
                    </p>
                  </div>
                  {main ? (
                    <ChosenPicture
                      name="main character image"
                      file={main}
                      error={errors.main_image}
                      onReplace={chooseMain}
                      onRemove={() => {
                        setMain(null)
                        changed('main_image')
                      }}
                      onUnreadable={() => setErrors((all) => ({ ...all, main_image: UNREADABLE }))}
                    />
                  ) : (
                    <>
                      <PictureDropZone
                        label="Main character image"
                        describedBy={errors.main_image ? 'main-image-hint main-image-error' : 'main-image-hint'}
                        invalid={!!errors.main_image}
                        onFiles={([file]) => chooseMain(file)}
                      />
                      {errors.main_image && (
                        <p id="main-image-error" className={styles.error} role="alert">
                          {errors.main_image}
                        </p>
                      )}
                    </>
                  )}
                </div>

                <fieldset className={styles.references}>
                  <legend className={styles.legend}>More pictures of the same character (optional)</legend>
                  <p id="more-images-hint" className={styles.muted}>
                    Up to {MAX_REFERENCES} pictures, 10 MB each. The video moves between them, so each view or pose gives
                    the character more to do. Check that every label is right: left and right mean the side of the picture
                    the character faces.
                  </p>
                  {references.map((r, i) => (
                    <ChosenPicture
                      key={r.key}
                      name={`picture ${i + 1}`}
                      file={r.file}
                      error={errors[`reference_images.${i}`]}
                      onReplace={(file) => replaceReference(i, file)}
                      onRemove={() => removeReference(i)}
                      onUnreadable={() => setErrors((all) => ({ ...all, [`reference_images.${i}`]: UNREADABLE }))}
                    >
                      <Select
                        label={`Picture ${i + 1} shows`}
                        value={r.label}
                        error={errors[`reference_labels.${i}`]}
                        onChange={(e) => updateReference(i, { label: e.target.value })}
                      >
                        <option value="" disabled>
                          Choose a label
                        </option>
                        {LABELS.map((label) => (
                          <option key={label}>{label}</option>
                        ))}
                      </Select>
                    </ChosenPicture>
                  ))}
                  {references.length < MAX_REFERENCES && (
                    <PictureDropZone
                      label="More pictures"
                      multiple
                      describedBy="more-images-hint"
                      invalid={!!errors.reference_images}
                      onFiles={addReferences}
                    />
                  )}
                  {(skipped.length > 0 || errors.reference_images) && (
                    <div className={styles.error} role="alert">
                      {errors.reference_images && <p className={styles.error}>{errors.reference_images}</p>}
                      {skipped.map((reason) => (
                        <p key={reason} className={styles.error}>
                          {reason}
                        </p>
                      ))}
                    </div>
                  )}
                </fieldset>
              </>
            )}

            <TextArea
              label="Story"
              hint="Say what the character does, step by step. Actions you have a picture for look best."
              placeholder="The character walks through a beautiful park, waves at the camera and sits under a tree."
              rows={4}
              max={MAX_PROMPT_CHARS}
              required
              value={prompt}
              error={errors.prompt}
              onChange={(e) => {
                setPrompt(e.target.value)
                changed('prompt')
              }}
            />

            <Select
              label="Video length"
              value={String(duration)}
              onChange={(e) => {
                setDuration(e.target.value === '15' ? 15 : 30)
                requestKey.current = newKey()
              }}
            >
              <option value="15">15 seconds</option>
              <option value="30">30 seconds</option>
            </Select>

            {!characterId && (
              <Checkbox
                label="I own these pictures or have permission to use them, including the likeness of any real person."
                hint="Required. We keep a record of this with your video."
                checked={rights}
                error={errors.rights_confirmed}
                onChange={(e) => {
                  setRights(e.target.checked)
                  changed('rights_confirmed')
                }}
              />
            )}

            {create.isError && tooLarge && (
              <Banner tone="danger" title="Could not make the video">
                These pictures are too large to send together. Use smaller files or fewer pictures.
              </Banner>
            )}
            {create.isError && fieldFailed && (
              <Banner tone="danger" title="Could not make the video">
                Fix the fields marked above and try again.
              </Banner>
            )}
            {create.isError && !tooLarge && !fieldFailed && !(create.error instanceof ApiError && Object.keys(create.error.fields).length) && (
              <Banner tone="danger" title="Could not make the video">
                {errMsg(create.error)}
              </Banner>
            )}
            {tooFewCredits && (
              <Banner tone="warning" title="Not enough credits" action={<Link to="/wallet?buy=1">Buy credits</Link>}>
                This video needs {pricePer30s} credits. You have {wallet.available_credits}.
              </Banner>
            )}

            <div>
              <Button
                type="submit"
                size="large"
                busy={create.isPending}
                busyLabel={characterId ? 'Starting your video…' : 'Uploading your pictures…'}
                disabled={tooFewCredits}
              >
                Generate Character Video{pricePer30s !== undefined ? ` · ${pricePer30s} credits` : ''}
              </Button>
            </div>
          </form>
        </Card>
      )}

      <CharacterVideos />
    </div>
  )
}

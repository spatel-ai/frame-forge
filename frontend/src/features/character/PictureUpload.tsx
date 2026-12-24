import { useEffect, useId, useRef, useState, type ChangeEvent, type DragEvent, type ReactNode } from 'react'
import { Button } from '../../components/form'
import { TrashIcon, UploadIcon } from '../../components/icons'
import { ACCEPT, formatSize } from './pictures'
import styles from './CharacterStudioPage.module.css'

interface PickerProps {
  /** Accessible name of the file input. */
  name: string
  multiple?: boolean
  onFiles: (files: File[]) => void
}

/** The hidden native file input and the function that opens it. */
function useFilePicker({ name, multiple, onFiles }: PickerProps) {
  const ref = useRef<HTMLInputElement>(null)
  function picked(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? [])
    event.target.value = '' // so the same file can be chosen again
    if (files.length > 0) onFiles(files)
  }
  const input = (
    <input ref={ref} type="file" hidden aria-label={name} accept={ACCEPT} multiple={multiple} onChange={picked} />
  )
  return { input, open: () => ref.current?.click() }
}

/** A drop area with a Browse Files button. */
export function PictureDropZone({
  label,
  describedBy,
  invalid,
  ...picker
}: Omit<PickerProps, 'name'> & { label: string; describedBy?: string; invalid?: boolean }) {
  const [dragging, setDragging] = useState(false)
  const { input, open } = useFilePicker({ name: label, ...picker })

  function drop(event: DragEvent) {
    event.preventDefault()
    setDragging(false)
    const files = Array.from(event.dataTransfer.files)
    if (files.length > 0) picker.onFiles(picker.multiple ? files : files.slice(0, 1))
  }
  return (
    <div
      className={`${styles.zone} ${dragging ? styles.dragging : ''} ${invalid ? styles.invalid : ''}`}
      data-testid={`drop: ${label}`}
      onDragOver={(e) => {
        e.preventDefault()
        setDragging(true)
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={drop}
    >
      <UploadIcon size={24} />
      <span className={styles.zoneText}>{picker.multiple ? 'Drag pictures here, or' : 'Drag a picture here, or'}</span>
      {input}
      <Button
        variant="secondary"
        aria-label={`Browse Files: ${label}`}
        aria-describedby={describedBy}
        data-invalid={invalid || undefined}
        onClick={open}
      >
        Browse Files
      </Button>
    </div>
  )
}

/** A chosen picture: preview, file name and size, with Replace and Remove. */
export function ChosenPicture({
  name,
  file,
  error,
  onReplace,
  onRemove,
  onUnreadable,
  children,
}: {
  /** What the buttons are about, e.g. "picture 2". */
  name: string
  file: File
  error?: string
  onReplace: (file: File) => void
  onRemove: () => void
  /** The browser could not show the file as a picture. */
  onUnreadable: () => void
  children?: ReactNode
}) {
  const errorId = useId()
  const [url, setUrl] = useState<string>()
  const { input, open } = useFilePicker({ name: `Replace ${name}`, onFiles: ([next]) => onReplace(next) })
  useEffect(() => {
    const made = URL.createObjectURL(file)
    setUrl(made)
    return () => URL.revokeObjectURL(made)
  }, [file])

  return (
    <div className={`${styles.chosen} ${error ? styles.invalid : ''}`} role="group" aria-label={name}>
      {url && <img className={styles.preview} src={url} alt={`Preview of ${file.name}`} onError={onUnreadable} />}
      <div className={styles.details}>
        <div>
          <p className={styles.fileName}>{file.name}</p>
          <p className={styles.muted}>{formatSize(file.size)}</p>
        </div>
        {children}
        <div className={styles.jobActions}>
          {input}
          <Button
            variant="secondary"
            aria-label={`Replace ${name}`}
            aria-describedby={error ? errorId : undefined}
            data-invalid={error ? true : undefined}
            onClick={open}
          >
            Replace
          </Button>
          <Button variant="quiet" aria-label={`Remove ${name}`} onClick={onRemove}>
            <TrashIcon /> Remove
          </Button>
        </div>
        {error && (
          <p id={errorId} className={styles.error} role="alert">
            {error}
          </p>
        )}
      </div>
    </div>
  )
}

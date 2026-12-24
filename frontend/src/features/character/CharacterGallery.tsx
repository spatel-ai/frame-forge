import type { PredefinedCharacter } from '../../api/client'
import { SelectableCard, SelectableCardGroup } from '../../components/form'
import styles from './CharacterStudioPage.module.css'

/** The ready-made characters, and the choice to use one's own pictures. `value` null = own pictures. */
export function CharacterGallery({
  characters,
  value,
  onChange,
}: {
  characters: PredefinedCharacter[]
  value: string | null
  onChange: (id: string | null) => void
}) {
  const chosen = characters.find((c) => c.id === value)
  return (
    <div className={styles.references}>
      <SelectableCardGroup legend="Choose your character">
        {characters.map((c) => (
          <SelectableCard
            key={c.id}
            label={c.name}
            description={c.description}
            media={<img className={styles.thumbnail} src={c.thumbnail_url} alt="" />}
            checked={value === c.id}
            onChange={() => onChange(c.id)}
          />
        ))}
        <SelectableCard
          label="My own pictures"
          description="Upload pictures of your own character."
          checked={value === null}
          onChange={() => onChange(null)}
        />
      </SelectableCardGroup>
      {chosen && (
        <details className={styles.sheet} key={chosen.id}>
          <summary>See everything {chosen.name} can do</summary>
          <img src={chosen.sheet_url} loading="lazy" alt={`${chosen.name}: ${chosen.pictures.join(', ')}`} />
        </details>
      )}
    </div>
  )
}

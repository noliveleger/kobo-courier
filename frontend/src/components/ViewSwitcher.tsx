import { Button, Menu } from '@mantine/core'
import { IconCaretDownFilled, IconCaretUpFilled } from '@tabler/icons-react'
import { useState } from 'react'
import type { ProjectView } from './ProjectList'

const VIEW_LABELS: Record<ProjectView, string> = { encrypted: 'Encrypted projects', all: 'All projects' }

interface ViewSwitcherProps {
  view: ProjectView
  onChange: (view: ProjectView) => void
}

/** Tells which list is shown, and opens a menu to choose the other one. */
export function ViewSwitcher({ view, onChange }: ViewSwitcherProps) {
  const [isOpen, setIsOpen] = useState(false)
  const Caret = isOpen ? IconCaretUpFilled : IconCaretDownFilled

  return (
    <Menu position='bottom-start' offset={2} width={240} opened={isOpen} onChange={setIsOpen}>
      <Menu.Target>
        <Button variant='transparent' px={0} rightSection={<Caret size={12} />}>
          {VIEW_LABELS[view]}
        </Button>
      </Menu.Target>
      <Menu.Dropdown>
        {(Object.keys(VIEW_LABELS) as ProjectView[]).map((item) => (
          <Menu.Item key={item} onClick={() => onChange(item)}>
            {VIEW_LABELS[item]}
          </Menu.Item>
        ))}
      </Menu.Dropdown>
    </Menu>
  )
}

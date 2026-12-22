import { Modal } from '@mantine/core'
import { IconX } from '@tabler/icons-react'
import classes from './Modal.module.css'
import { KOBO_Z_INDEX } from './zIndex'

export const KOBO_MODAL_OVERLAY_PROPS = {
  backgroundOpacity: 0.2,
  color: 'var(--mantine-color-black)',
  zIndex: KOBO_Z_INDEX.modalOverlay,
} as const

/** For a modal opened on top of another modal, e.g. a confirmation inside the Sharing modal. */
export const KOBO_NESTED_MODAL_PROPS = {
  zIndex: KOBO_Z_INDEX.nestedModal,
  overlayProps: { ...KOBO_MODAL_OVERLAY_PROPS, zIndex: KOBO_Z_INDEX.nestedModalOverlay },
} as const

export const KOBO_MODAL_SHARED_PROPS = {
  zIndex: KOBO_Z_INDEX.modal,
  overlayProps: KOBO_MODAL_OVERLAY_PROPS,
  closeButtonProps: {
    icon: <IconX size={20} />,
    'aria-label': 'Close',
  },
  padding: 'lg',
  centered: true,
} as const

export const ModalThemeKobo = Modal.extend({
  defaultProps: KOBO_MODAL_SHARED_PROPS,
  classNames: classes,
})

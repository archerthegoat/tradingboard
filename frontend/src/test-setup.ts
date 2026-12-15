import '@testing-library/jest-dom/vitest'
import { cleanup, configure } from '@testing-library/react'
import { afterEach } from 'vitest'

if (typeof document !== 'undefined') {
  configure({ asyncUtilTimeout: 3000 })
}

afterEach(() => {
  if (typeof document !== 'undefined') cleanup()
})

// jsdom does not implement modal dialogs.
if (typeof HTMLDialogElement !== 'undefined') {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true
  }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false
  }
}

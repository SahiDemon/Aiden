import React, { forwardRef, useRef } from 'react'
import { motion, useMotionValue, useSpring, useReducedMotion } from 'framer-motion'

/** Button that leans toward a fine pointer and compresses on press. Touch and keyboard get the press only. */
const MagneticButton = forwardRef(function MagneticButton({ strength = 0.28, children, onPointerMove, onPointerLeave, ...props }, forwardedRef) {
  const reduce = useReducedMotion()
  const local = useRef(null)
  const x = useMotionValue(0)
  const y = useMotionValue(0)
  const sx = useSpring(x, { stiffness: 320, damping: 24, mass: 0.4 })
  const sy = useSpring(y, { stiffness: 320, damping: 24, mass: 0.4 })
  const setRefs = node => {
    local.current = node
    if (typeof forwardedRef === 'function') forwardedRef(node)
    else if (forwardedRef) forwardedRef.current = node
  }
  const move = event => {
    if (onPointerMove) onPointerMove(event)
    if (reduce || event.pointerType !== 'mouse' || !local.current || props.disabled) return
    const rect = local.current.getBoundingClientRect()
    x.set((event.clientX - (rect.left + rect.width / 2)) * strength)
    y.set((event.clientY - (rect.top + rect.height / 2)) * strength)
  }
  const leave = event => {
    if (onPointerLeave) onPointerLeave(event)
    x.set(0); y.set(0)
  }
  return (
    <motion.button
      ref={setRefs}
      type="button"
      style={{ x: sx, y: sy }}
      whileTap={props.disabled ? undefined : { scale: 0.95 }}
      transition={{ type: 'spring', stiffness: 520, damping: 30 }}
      onPointerMove={move}
      onPointerLeave={leave}
      {...props}
    >{children}</motion.button>
  )
})
export default MagneticButton

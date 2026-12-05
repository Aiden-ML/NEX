'use client';

import {
  createContext,
  useContext,
  type ComponentProps,
  type ElementType,
  type ReactNode,
} from 'react';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from './dropdown-menu';

const MenuPlacement = createContext({
  side: 'bottom' as 'top' | 'bottom' | 'left' | 'right',
  align: 'start' as 'start' | 'end',
  width: undefined as number | undefined,
  offset: 8,
});

/** Shadcn menu composition preserves native focus navigation and existing feature actions. */
function Root({
  children,
  position = 'bottom-start',
  width,
  offset = 8,
  opened,
  onChange,
}: {
  children: ReactNode;
  position?: string;
  width?: number;
  offset?: number;
  opened?: boolean;
  onChange?: (opened: boolean) => void;
  shadow?: string;
  keepMounted?: boolean;
  keepMountedMode?: string;
}) {
  const [side, align = 'start'] = position.split('-');
  return (
    <MenuPlacement.Provider
      value={{ side: side as 'bottom', align: align as 'start', width, offset }}
    >
      <DropdownMenu open={opened} onOpenChange={onChange}>
        {children}
      </DropdownMenu>
    </MenuPlacement.Provider>
  );
}
function Target({ children }: { children: ReactNode }) {
  return <DropdownMenuTrigger asChild>{children}</DropdownMenuTrigger>;
}
function Content({
  children,
  p: padding,
  miw,
  className,
  ...props
}: Omit<ComponentProps<typeof DropdownMenuContent>, 'children'> & {
  children: ReactNode;
  p?: number | string;
  miw?: number;
}) {
  const { side, align, width, offset } = useContext(MenuPlacement);
  return (
    <DropdownMenuContent
      {...props}
      side={side}
      align={align}
      sideOffset={offset}
      className={className}
      style={{ width, minWidth: miw, padding: padding === 'md' ? 16 : padding }}
      onCloseAutoFocus={(event) => {
        if (document.querySelector('[role="dialog"]')) {
          event.preventDefault();
        }
      }}
    >
      {children}
    </DropdownMenuContent>
  );
}
function Item({
  children,
  leftSection,
  color,
  component: Component,
  href,
  ...props
}: ComponentProps<typeof DropdownMenuItem> & {
  leftSection?: ReactNode;
  color?: string;
  component?: ElementType;
  href?: string;
}) {
  const content = (
    <>
      {leftSection}
      {children}
    </>
  );
  return Component ? (
    <DropdownMenuItem {...props} variant={color === 'red' ? 'destructive' : 'default'} asChild>
      <Component href={href}>{content}</Component>
    </DropdownMenuItem>
  ) : (
    <DropdownMenuItem {...props} variant={color === 'red' ? 'destructive' : 'default'}>
      {content}
    </DropdownMenuItem>
  );
}
function Sub({ children }: { children: ReactNode; position?: string; offset?: number }) {
  return <DropdownMenuSub>{children}</DropdownMenuSub>;
}
function SubTarget({ children }: { children: ReactNode }) {
  return children;
}
function SubItem({ children, leftSection }: { children: ReactNode; leftSection?: ReactNode }) {
  return (
    <DropdownMenuSubTrigger>
      {leftSection}
      {children}
    </DropdownMenuSubTrigger>
  );
}
function SubContent({ children, miw }: { children: ReactNode; miw?: number }) {
  return <DropdownMenuSubContent style={{ minWidth: miw }}>{children}</DropdownMenuSubContent>;
}
export const AppMenu = Object.assign(Root, {
  Target,
  Dropdown: Content,
  Item,
  Label: DropdownMenuLabel,
  Divider: DropdownMenuSeparator,
  Sub: Object.assign(Sub, { Target: SubTarget, Item: SubItem, Dropdown: SubContent }),
});

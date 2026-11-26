import { Pipe, PipeTransform } from '@angular/core';
import { marked } from 'marked';

/** The advisor answers in Markdown. Angular sanitises the HTML it is bound to. */
@Pipe({ name: 'markdown' })
export class MarkdownPipe implements PipeTransform {
  transform(value: string | null | undefined): string {
    return marked.parse(value ?? '', { async: false, gfm: true, breaks: true }) as string;
  }
}
